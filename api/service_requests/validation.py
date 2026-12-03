"""The request forms' rules. Every message names the field and what to fix.

RequestSerializer holds what every service shares (who it is for, cash or
credit, pricing, another currency, payment); each service's subclass adds only
the fields of its approval email template.

Pricing:
- revenue = selling price - cost price; negative is refused, zero must be
  confirmed (`confirm_zero_revenue`);
- with the discount section (optional; required for affiliates) the cost price
  is worked out: published fare - commission given to the customer, and the
  balance commission is net commission - commission given (`ticket_costs`);
- an amount in another currency needs its rate, and amount x rate must cover
  the selling price; a credit client in another currency must give both.
"""

import re
from collections.abc import Mapping
from decimal import Decimal, localcontext

from django.core.exceptions import ValidationError as DjangoValidationError

from rest_framework import serializers
from rest_framework.fields import SkipField, get_error_detail

from clients.models import CreditClient, Currency

from .models import PnrClaim, ServiceRequest

PNR_PATTERN = re.compile(r'^[A-Z0-9]{5,8}$')
ROUTE_PATTERN = re.compile(r'^[A-Z]{3}(-[A-Z]{3})+$')
MAX_PASSENGERS = 50
FOREIGN_CURRENCIES = [code for code in Currency.values if code != Currency.NGN]

EVIDENCE_TYPES = {
    'image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/heic', 'image/heif', 'application/pdf',
}
EVIDENCE_MAX_BYTES = 5 * 1024 * 1024


def ticket_costs(published_fare, net_commission, commission_given):
    """(cost price, balance commission) from the discount section.

    The formula is the one Tourism uses today (confirmed 2026-11-27); change it here only.
    """
    return published_fare - commission_given, net_commission - commission_given


def money(**kwargs):
    kwargs.setdefault('max_digits', 18)
    kwargs.setdefault('decimal_places', 2)
    kwargs.setdefault('min_value', Decimal('0'))
    return serializers.DecimalField(**kwargs)


# The largest amount a money column holds (18 digits, 2 after the point).
MAX_MONEY = Decimal('9999999999999999.99')
# No currency is worth more than this many Naira; a bigger rate is a typo.
MAX_EXCHANGE_RATE = Decimal('1000000')


def converted(amount, rate):
    """amount × rate in Naira, rounded to kobo, with room for any accepted inputs."""
    with localcontext(prec=60):
        return (amount * rate).quantize(Decimal('0.01'))


def naira(amount):
    return f'₦{amount:,.2f}'


class EvidenceSerializer(serializers.Serializer):
    # Empty while only checking the form: the file is uploaded after the check passes.
    object_key = serializers.CharField(max_length=500, allow_blank=True)
    file_name = serializers.CharField(max_length=255)
    content_type = serializers.CharField(max_length=100)
    size = serializers.IntegerField(min_value=1, max_value=EVIDENCE_MAX_BYTES)

    def validate_content_type(self, value):
        value = value.split(';')[0].strip().lower()
        if value not in EVIDENCE_TYPES:
            raise serializers.ValidationError('Payment evidence must be an image or a PDF.')
        return value


def people_field():
    """People listed one per line (passengers, applicants, guests)."""
    return serializers.ListField(
        child=serializers.CharField(max_length=150, trim_whitespace=True, allow_blank=True),
        allow_empty=True,
        max_length=MAX_PASSENGERS,
    )


def clean_names(value, message):
    names = [' '.join(name.split()) for name in value if name and name.strip()]
    if not names:
        raise serializers.ValidationError(message)
    return names


def text(max_length):
    return serializers.CharField(max_length=max_length, trim_whitespace=True)


def collect(serializer, data):
    """Run every field of the serializer, keeping what is valid and every error,
    so the checks that compare fields can still run and report at once."""
    values, errors = {}, {}
    for field in serializer._writable_fields:
        validate_method = getattr(serializer, f'validate_{field.field_name}', None)
        primitive = field.get_value(data)
        try:
            value = field.run_validation(primitive)
            if validate_method is not None:
                value = validate_method(value)
        except serializers.ValidationError as exc:
            errors[field.field_name] = exc.detail
        except DjangoValidationError as exc:
            errors[field.field_name] = get_error_detail(exc)
        except SkipField:
            pass
        else:
            values[field.field_name] = value
    return values, errors


def check_discount(data, errors, field_errors, *, affiliate=False):
    """The ticket discount section: all or nothing (required for affiliates).
    Sets the cost price and balance commission from it; otherwise the cost price
    must have been typed. Returns nothing; problems go into `errors`."""
    discount = [data.get('published_fare'), data.get('net_commission'), data.get('commission_given')]
    labels = {'published_fare': 'Published fare', 'net_commission': 'Net commission', 'commission_given': 'Commission given to the customer'}
    has_discount = any(value is not None for value in discount)
    if affiliate or has_discount:
        for field, label in labels.items():
            if data.get(field) is None and field not in field_errors:
                errors[field] = (
                    f'{label} is required for affiliates.' if affiliate
                    else f'{label} is required when the discount section is used.'
                )
    data['balance_commission'] = None
    discount_ok = not any(field in errors or field in field_errors for field in labels)
    if discount_ok and (has_discount or affiliate):
        fare, net, given = discount
        if net > fare:
            errors['net_commission'] = 'Net commission cannot be more than the published fare.'
        if given > net:
            errors['commission_given'] = 'Commission given to the customer cannot be more than the net commission.'
        if not ({'net_commission', 'commission_given'} & set(errors)):
            data['cost_price'], data['balance_commission'] = ticket_costs(fare, net, given)
    elif discount_ok and data.get('cost_price') is None and 'cost_price' not in field_errors:
        errors['cost_price'] = 'Cost price is required.'


# Each service's own fields, exactly as its approval template has them. A
# standalone request and a travel package component use the same class.

class TicketFields(serializers.Serializer):
    names_field = 'passengers'

    passengers = people_field()
    airline = text(100)
    pnr = serializers.CharField(max_length=20, trim_whitespace=True)
    departure_date = serializers.DateField()
    return_date = serializers.DateField(required=False, allow_null=True)
    route = text(100)
    vendor = text(150)
    published_fare = money(required=False, allow_null=True)
    net_commission = money(required=False, allow_null=True)
    commission_given = money(required=False, allow_null=True)

    def validate_pnr(self, value):
        value = value.replace(' ', '').upper()
        if not PNR_PATTERN.match(value):
            raise serializers.ValidationError('PNR must be 5 to 8 letters and numbers, e.g. AB3ZKB.')
        return value

    def validate_route(self, value):
        value = value.replace(' ', '').upper()
        if not ROUTE_PATTERN.match(value):
            raise serializers.ValidationError('Route must be airport codes separated by hyphens, e.g. LOS-ABV or LOS-SEZ-LOS.')
        return value

    def validate_passengers(self, value):
        return clean_names(value, 'Add at least one passenger.')

    def fields_check(self, data, errors):
        if data.get('return_date') and data.get('departure_date') and data['return_date'] < data['departure_date']:
            errors['return_date'] = 'Return date cannot be before the departure date.'


class VisaFields(serializers.Serializer):
    """The visa template: applicants, visa country and type, vendor / processing agent."""

    names_field = 'applicants'

    applicants = people_field()
    country = text(100)
    visa_type = text(100)
    vendor = text(150)

    def validate_applicants(self, value):
        return clean_names(value, 'Add at least one applicant.')

    def fields_check(self, data, errors):
        pass


class HotelFields(serializers.Serializer):
    """The hotel template: guests, check-in and check-out, hotel, location, vendor
    / booking platform, and the room type (added 2026-12-03 to match packages)."""

    names_field = 'guests'

    guests = people_field()
    check_in = serializers.DateField()
    check_out = serializers.DateField()
    hotel_name = text(150)
    location = text(150)
    room_type = serializers.CharField(max_length=150, required=False, allow_blank=True, trim_whitespace=True)
    vendor = text(150)

    def validate_guests(self, value):
        return clean_names(value, 'Add at least one guest.')

    def fields_check(self, data, errors):
        if data.get('check_in') and data.get('check_out') and data['check_out'] <= data['check_in']:
            errors['check_out'] = 'Check-out must be after check-in.'


class OtherServiceFields(serializers.Serializer):
    """The other-services template: service type, provider / company, service date and duration, vendor / supplier."""

    names_field = None

    service_type = text(100)
    provider = text(150)
    service_date = serializers.DateField()
    duration = text(100)
    vendor = text(150)

    def fields_check(self, data, errors):
        pass


class RequestSerializer(serializers.Serializer):
    """What every service's form shares (who it is for, cash or credit, pricing,
    another currency, payment). Each service adds its fields class after it."""

    # Only tickets have the affiliate version and the airline discount section.
    uses_discount = False
    names_field = None
    # The amount in the other currency is worked out (a package's sum of its
    # components' amounts), so problems with it are reported on the components.
    derived_foreign_amount = False

    payment_type = serializers.ChoiceField(choices=ServiceRequest.PaymentType.choices)
    party_type = serializers.ChoiceField(choices=ServiceRequest.PartyType.choices, required=False, default='client')
    client_id = serializers.UUIDField(required=False, allow_null=True)
    client_name = serializers.CharField(max_length=200, required=False, allow_blank=True, trim_whitespace=True)

    selling_price = money()
    cost_price = money(required=False, allow_null=True)
    confirm_zero_revenue = serializers.BooleanField(required=False, default=False)

    foreign_currency = serializers.CharField(max_length=3, required=False, allow_blank=True)
    foreign_amount = money(required=False, allow_null=True)
    exchange_rate = serializers.DecimalField(
        max_digits=18, decimal_places=6, min_value=Decimal('0'), max_value=MAX_EXCHANGE_RATE,
        required=False, allow_null=True,
    )

    amount_paid = money(required=False, allow_null=True)
    evidence = EvidenceSerializer(required=False, allow_null=True)
    # "New request from this one": the cancelled request this copies.
    created_from = serializers.UUIDField(required=False, allow_null=True)
    # Check everything but save nothing. The portal does this before uploading
    # the payment evidence, so a form with mistakes never puts a file in storage.
    check_only = serializers.BooleanField(required=False, default=False)
    # One per form, the same on every attempt (see services.submitted_with_token).
    client_token = serializers.UUIDField(required=False, allow_null=True)

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            raise serializers.ValidationError({'non_field_errors': ['Send the form as an object.']})
        values, errors = collect(self, data)
        self.cross_check(values, errors)
        if errors:
            raise serializers.ValidationError(errors)
        return values

    def cross_check(self, data, field_errors):
        errors = {}
        client = self.check_client(data, errors, field_errors)
        # The service's own checks (dates in order and so on), from its fields class.
        fields_check = getattr(self, 'fields_check', None)
        if fields_check:
            fields_check(data, errors)
        self.check_pricing(data, errors, field_errors)
        self.check_rest(data, errors, field_errors, client)
        for field, message in errors.items():
            field_errors.setdefault(field, [message] if isinstance(message, str) else message)

    def check_client(self, data, errors, field_errors):
        """Who it is for: the chosen credit client, or the typed name."""
        client = None
        payment_type = data.get('payment_type')
        party_type = data.get('party_type')
        if payment_type == ServiceRequest.PaymentType.CREDIT:
            client_id = data.get('client_id')
            client = CreditClient.objects.filter(pk=client_id).first() if client_id else None
            if client is None:
                errors['client_id'] = 'Choose the credit client.'
            elif client.status != CreditClient.Status.ACTIVE:
                errors['client_id'] = f'{client.name} is inactive and cannot take requests on credit.'
            else:
                data['client_name'] = client.name
        elif payment_type and not data.get('client_name') and 'client_name' not in field_errors:
            errors['client_name'] = 'Affiliate name is required.' if party_type == 'affiliate' else 'Client name is required.'
        data['client'] = client
        if not self.uses_discount:
            data['party_type'] = ServiceRequest.PartyType.CLIENT
        return client

    def check_pricing(self, data, errors, field_errors):
        """The cost price: worked out from the ticket discount, or typed."""
        if self.uses_discount:
            check_discount(data, errors, field_errors, affiliate=data.get('party_type') == ServiceRequest.PartyType.AFFILIATE)
        else:
            data['balance_commission'] = None
            if data.get('cost_price') is None and 'cost_price' not in field_errors:
                errors['cost_price'] = 'Cost price is required.'

    def check_rest(self, data, errors, field_errors, client):
        """Revenue, another currency and payment."""
        payment_type = data.get('payment_type')
        # Revenue.
        if data.get('selling_price') is None:
            pass
        elif data['selling_price'] <= 0:
            errors['selling_price'] = 'Selling price must be more than 0.'
        elif data.get('cost_price') is not None and 'cost_price' not in errors:
            revenue = data['selling_price'] - data['cost_price']
            data['revenue'] = revenue
            if revenue < 0:
                errors['selling_price'] = (
                    f'Selling price is below the cost price: revenue would be {naira(revenue)}.'
                )
            elif revenue == 0 and not data.get('confirm_zero_revenue'):
                errors['confirm_zero_revenue'] = 'There is no profit on this transaction. Confirm to submit anyway.'

        # Amount in another currency.
        amount, rate = data.get('foreign_amount'), data.get('exchange_rate')
        currency = (data.get('foreign_currency') or '').upper()
        typed = not self.derived_foreign_amount
        if client is not None and client.currency != Currency.NGN:
            currency = client.currency
            if amount is None and typed:
                errors['foreign_amount'] = f'{client.name} is billed in {currency}: enter the amount in {currency}.'
            if rate is None:
                errors['exchange_rate'] = f'Enter the {currency} to Naira exchange rate used.'
        elif amount is not None or rate is not None or currency:
            if amount is None and typed:
                errors['foreign_amount'] = 'Enter the amount in the other currency, or clear the exchange rate.'
            if rate is None:
                errors['exchange_rate'] = 'Enter the exchange rate used, or clear the amount in the other currency.'
            if currency not in FOREIGN_CURRENCIES:
                errors['foreign_currency'] = f'Choose the other currency: {", ".join(FOREIGN_CURRENCIES)}.'
        if typed and amount is not None and amount <= 0 and 'foreign_amount' not in errors:
            errors['foreign_amount'] = 'Amount in the other currency must be more than 0.'
        if rate is not None and rate <= 0 and 'exchange_rate' not in errors:
            errors['exchange_rate'] = 'Exchange rate must be more than 0.'
        if typed and amount and rate and amount > 0 and rate > 0 and data.get('selling_price') and 'selling_price' not in errors:
            converted_amount = converted(amount, rate)
            if converted_amount < data['selling_price']:
                errors['foreign_amount'] = (
                    f'{currency} {amount:,.2f} × {rate:,} = {naira(converted_amount)}, which is less than the '
                    f'selling price of {naira(data["selling_price"])}.'
                )
        uses_foreign = amount is not None or (client is not None and client.currency != Currency.NGN) or (
            self.derived_foreign_amount and rate is not None
        )
        data['foreign_currency'] = currency if uses_foreign else ''

        # Payment.
        if payment_type == ServiceRequest.PaymentType.CASH:
            paid = data.get('amount_paid')
            if paid is None:
                if 'amount_paid' not in field_errors:
                    errors['amount_paid'] = 'Amount paid is required.'
            elif data.get('selling_price') is not None and paid < data['selling_price']:
                errors['amount_paid'] = (
                    f'Amount paid ({naira(paid)}) is less than the selling price ({naira(data["selling_price"])}). '
                    'Cash requests must be paid in full.'
                )
            if not data.get('evidence') and 'evidence' not in field_errors:
                errors['evidence'] = 'Attach the payment evidence (an image or a PDF).'
        else:
            data['amount_paid'] = None
            data['evidence'] = None


class TicketRequestSerializer(RequestSerializer, TicketFields):
    uses_discount = True
    names_field = 'passengers'


class VisaRequestSerializer(RequestSerializer, VisaFields):
    names_field = 'applicants'


class HotelRequestSerializer(RequestSerializer, HotelFields):
    names_field = 'guests'


class OtherServiceRequestSerializer(RequestSerializer, OtherServiceFields):
    names_field = None


SERIALIZERS = {
    'ticket': TicketRequestSerializer,
    'visa': VisaRequestSerializer,
    'hotel': HotelRequestSerializer,
    'other_service': OtherServiceRequestSerializer,
}


# Travel packages -------------------------------------------------------------

MAX_COMPONENTS = 30


class ComponentPricing(serializers.Serializer):
    """A package component's own money: its selling and cost prices (the cost
    worked out from the ticket discount for flights), and its amount in the
    package's other currency when the package uses one."""

    uses_discount = False

    selling_price = money()
    cost_price = money(required=False, allow_null=True)
    foreign_amount = money(required=False, allow_null=True)

    def check(self, data, errors, field_errors, *, currency, uses_foreign, rate):
        """`uses_foreign`: the package uses another currency, so an amount is
        needed; `rate`: the package's rate when it is valid, for the cover check."""
        fields_check = getattr(self, 'fields_check', None)
        if fields_check:
            fields_check(data, errors)
        if self.uses_discount:
            check_discount(data, errors, field_errors)
        else:
            data['balance_commission'] = None
            if data.get('cost_price') is None and 'cost_price' not in field_errors:
                errors['cost_price'] = 'Cost price is required.'
        selling = data.get('selling_price')
        if selling is not None and selling <= 0:
            errors['selling_price'] = 'Selling price must be more than 0.'
        amount = data.get('foreign_amount')
        if not uses_foreign:
            data['foreign_amount'] = None
        elif amount is None:
            if 'foreign_amount' not in field_errors:
                errors['foreign_amount'] = f'Enter the amount in {currency or "the other currency"}.'
        elif amount <= 0:
            errors['foreign_amount'] = 'Amount must be more than 0.'
        elif selling and rate and 'selling_price' not in errors:
            converted_amount = converted(amount, rate)
            if converted_amount < selling:
                errors['foreign_amount'] = (
                    f'{currency} {amount:,.2f} × {rate:,} = {naira(converted_amount)}, which is less than its '
                    f'selling price of {naira(selling)}.'
                )


class FlightComponent(ComponentPricing, TicketFields):
    uses_discount = True


class HotelComponent(ComponentPricing, HotelFields):
    pass


class VisaComponent(ComponentPricing, VisaFields):
    pass


class OtherServiceComponent(ComponentPricing, OtherServiceFields):
    pass


COMPONENTS = {
    'ticket': FlightComponent,
    'hotel': HotelComponent,
    'visa': VisaComponent,
    'other_service': OtherServiceComponent,
}
# What each component keeps as its details (its service's own fields).
COMPONENT_DETAIL_FIELDS = {
    kind: [name for name in cls().fields if name not in ComponentPricing().fields]
    for kind, cls in COMPONENTS.items()
}


class TravelPackageSerializer(RequestSerializer):
    """The travel package template: travellers, travel dates, package name and
    primary vendor, then any number of flights, hotels, visas and other
    services, each with its service's own fields. Prices are worked out from
    the components; the revenue rules apply to the package's total only."""

    names_field = 'travellers'
    derived_foreign_amount = True

    # Worked out from the components.
    selling_price = money(required=False, allow_null=True)

    travellers = people_field()
    travel_start = serializers.DateField()
    travel_end = serializers.DateField(required=False, allow_null=True)
    package_name = text(200)
    primary_vendor = text(150)
    components = serializers.ListField(child=serializers.DictField(), allow_empty=True, max_length=MAX_COMPONENTS)

    def validate_travellers(self, value):
        return clean_names(value, 'Add at least one traveller.')

    def fields_check(self, data, errors):
        if data.get('travel_end') and data.get('travel_start') and data['travel_end'] < data['travel_start']:
            errors['travel_end'] = 'The travel end date cannot be before the start date.'

    def check_pricing(self, data, errors, field_errors):
        client = data.get('client')
        if client is not None and client.currency != Currency.NGN:
            currency = client.currency
        else:
            currency = (data.get('foreign_currency') or '').upper()
        rate = data.get('exchange_rate')
        uses_foreign = rate is not None or bool(currency)
        # A missing or wrong rate is reported by the shared checks; the
        # components still need their amounts, but cannot be checked against it.
        valid_rate = rate if rate and rate > 0 else None

        raw = data.get('components') or []
        if not raw and 'components' not in field_errors:
            errors['components'] = 'Add at least one flight, hotel, visa or other service.'
            return
        cleaned, problems, pnrs = [], {}, {}
        for index, item in enumerate(raw):
            kind = item.get('kind')
            cls = COMPONENTS.get(kind) if isinstance(kind, str) else None
            if cls is None:
                problems[str(index)] = {'kind': ['Choose flight, hotel, visa or other service.']}
                continue
            serializer = cls()
            values, item_errors = collect(serializer, item)
            own = {}
            serializer.check(values, own, item_errors, currency=currency, uses_foreign=uses_foreign, rate=valid_rate)
            if kind == 'ticket' and values.get('pnr'):
                pnr = values['pnr']
                if pnr in pnrs:
                    own['pnr'] = f'Flight {pnrs[pnr] + 1} in this package already uses this PNR.'
                elif PnrClaim.objects.filter(pnr=pnr).exists():
                    own['pnr'] = 'Another request already uses this PNR.'
                pnrs.setdefault(pnr, index)
            for field, message in own.items():
                item_errors.setdefault(field, [message])
            if item_errors:
                problems[str(index)] = item_errors
            cleaned.append((kind, values))
        if problems:
            errors['components'] = problems
            return

        data['components'] = cleaned
        data['cost_price'] = sum((values['cost_price'] for _kind, values in cleaned), Decimal('0'))
        data['selling_price'] = sum((values['selling_price'] for _kind, values in cleaned), Decimal('0'))
        data['balance_commission'] = None
        if uses_foreign:
            data['foreign_amount'] = sum((values['foreign_amount'] or Decimal('0') for _kind, values in cleaned), Decimal('0'))
        else:
            data['foreign_amount'] = None
            data['foreign_currency'] = ''
        # Each price fits, but the package's totals must fit too.
        totals = (data['selling_price'], data['cost_price'], data['foreign_amount'] or Decimal('0'))
        if any(total > MAX_MONEY for total in totals):
            errors['components'] = (
                f'The package total is too large: it can be at most {naira(MAX_MONEY)}. Check the prices.'
            )


SERIALIZERS['travel_package'] = TravelPackageSerializer
