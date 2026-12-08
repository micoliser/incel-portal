"""The request forms' rules. Every message names the field and what to fix.

RequestSerializer holds what every service shares (who it is for, cash or
credit, pricing, another currency, payment); each service's subclass adds only
the fields of its approval email template.

Pricing:
- revenue = selling price - cost price; negative is refused, zero must be
  confirmed (`confirm_zero_revenue`);
- with the discount section (optional; required for affiliates) the cost price
  is worked out: published fare - net commission, and the balance commission
  is net commission - commission given (`ticket_costs`).

Currencies (team review of 2026-12-07). The discount, the pricing and the cash
payment are each in Naira or in another currency with its rate, typed on the
transaction. Amounts are typed in their section's currency; the Naira amounts
(amount x rate) are worked out and saved next to them, so totals stay in Naira.
- One currency has one rate on a transaction: a second section in the same
  currency must use the same rate.
- The discount's cost becomes the cost price in the pricing currency: the same
  amount when the currency is the same, otherwise discount cost x discount
  rate / pricing rate (through Naira).
- A credit client is priced in its own currency, and charged the selling price
  as typed.
- Amount received >= selling price: compared as typed when the payment and the
  pricing are in the same currency, otherwise in Naira.
"""

import re
from collections.abc import Mapping
from decimal import Decimal, localcontext

from django.core.exceptions import ValidationError as DjangoValidationError

from rest_framework import serializers
from rest_framework.fields import SkipField, get_error_detail

from clients import people
from clients.models import CreditClient, Currency
from clients.serializers import PersonField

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

    Cost price = published fare - net commission (changed from "- commission
    given" after the team review of 2026-12-07; requests saved before keep the
    cost price they were saved with). Change it here only, and in the portal's
    wizard model (costFromDiscount).
    """
    return published_fare - net_commission, net_commission - commission_given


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


def rate_field():
    return serializers.DecimalField(
        max_digits=18, decimal_places=6, min_value=Decimal('0'), max_value=MAX_EXCHANGE_RATE,
        required=False, allow_null=True,
    )


def currency_field():
    return serializers.CharField(max_length=3, required=False, allow_blank=True)


# A section whose currency or rate is wrong: its amounts cannot be converted.
INVALID = object()


def check_currency(data, errors, field_errors, currency_field_name, rate_field_name, *, rates, fixed=None, billed=None):
    """A section's currency: None for Naira, (currency, rate) for another, or
    INVALID. `rates` holds the rate each currency already has on this
    transaction ({currency: rate}). `fixed`: the currency the section must be
    in (a credit client's), `billed`: the client's name for that message."""
    currency = (data.get(currency_field_name) or '').strip().upper()
    if fixed is not None:
        if currency and currency != fixed and not (fixed == Currency.NGN and currency == ''):
            fixed_label = 'Naira' if fixed == Currency.NGN else fixed
            errors[currency_field_name] = f'{billed} is billed in {fixed_label}: price it in {fixed_label}.'
            return INVALID
        currency = fixed
    if currency in ('', Currency.NGN):
        data[currency_field_name], data[rate_field_name] = '', None
        return None
    if currency not in FOREIGN_CURRENCIES:
        errors[currency_field_name] = f'Choose the currency: {", ".join(FOREIGN_CURRENCIES)}.'
        return INVALID
    data[currency_field_name] = currency
    rate = data.get(rate_field_name)
    if rate is None:
        if rate_field_name not in field_errors:
            errors[rate_field_name] = f'Enter the {currency} to Naira exchange rate used.'
        return INVALID
    if rate <= 0:
        errors[rate_field_name] = 'Exchange rate must be more than 0.'
        return INVALID
    earlier = rates.get(currency)
    if earlier is not None and earlier != rate:
        errors[rate_field_name] = (
            f'{currency} already has the rate {earlier.normalize():,f} on this transaction. '
            'One currency has one rate: use the same rate.'
        )
        return INVALID
    rates.setdefault(currency, rate)
    return (currency, rate)


def to_naira(amount, fx):
    """An amount typed in a section's currency, in Naira (None if it cannot be worked out)."""
    if amount is None or fx is INVALID:
        return None
    return amount if fx is None else converted(amount, fx[1])


def between(amount, source, target):
    """An amount from one section's currency into another's, through Naira:
    amount x source rate / target rate, rounded to 2 decimals. The same
    currency (so the same rate) keeps the amount."""
    if amount is None or source is INVALID or target is INVALID:
        return None
    if (source[0] if source else None) == (target[0] if target else None):
        return amount
    with localcontext(prec=60):
        naira_amount = amount * source[1] if source else amount
        return (naira_amount / target[1] if target else naira_amount).quantize(Decimal('0.01'))


def put_naira(data, errors, fx, fields):
    """Replace each typed amount with its Naira amount, keeping the typed one as
    foreign_<field> when the section is in another currency."""
    for field in fields:
        typed = data.get(field)
        data[f'foreign_{field}'] = typed if fx and fx is not INVALID else None
        if typed is None:
            continue
        value = to_naira(typed, fx)
        if value is not None and value > MAX_MONEY:
            errors.setdefault(field, f'In Naira this is {naira(value)}, more than the largest amount allowed. Check the amount and rate.')
        data[field] = value


def money_label(amount, fx):
    if fx and fx is not INVALID:
        return f'{fx[0]} {amount:,.2f}'
    return naira(amount)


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


def check_discount(data, errors, field_errors, *, rates, affiliate=False):
    """The ticket discount section: all or nothing (required for affiliates),
    in Naira or its own currency. Returns (used, its currency, the cost worked
    out from it, in that currency); problems go into `errors`. The amounts in
    `data` become Naira, with the typed ones kept as foreign_<field>."""
    amounts = ['published_fare', 'net_commission', 'commission_given']
    labels = {'published_fare': 'Published fare', 'net_commission': 'Net commission', 'commission_given': 'Commission given to the customer'}
    has_discount = any(data.get(field) is not None for field in amounts)
    used = affiliate or has_discount
    data['balance_commission'] = None
    if not used:
        for field in amounts + ['balance_commission']:
            data[f'foreign_{field}'] = None
        data['discount_currency'], data['discount_rate'] = '', None
        return False, None, None
    for field, label in labels.items():
        if data.get(field) is None and field not in field_errors:
            errors[field] = (
                f'{label} is required for affiliates.' if affiliate
                else f'{label} is required when the discount section is used.'
            )
    fx = check_currency(data, errors, field_errors, 'discount_currency', 'discount_rate', rates=rates)
    cost = None
    if not any(field in errors or field in field_errors for field in labels):
        fare, net, given = (data[field] for field in amounts)
        if net > fare:
            errors['net_commission'] = 'Net commission cannot be more than the published fare.'
        if given > net:
            errors['commission_given'] = 'Commission given to the customer cannot be more than the net commission.'
        if not ({'net_commission', 'commission_given'} & set(errors)):
            cost, data['balance_commission'] = ticket_costs(fare, net, given)
    put_naira(data, errors, fx, amounts + ['balance_commission'])
    return True, fx, cost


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
    discount_currency = currency_field()
    discount_rate = rate_field()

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
    payment, each in Naira or another currency). Each service adds its fields
    class after it."""

    # Only tickets have the affiliate version and the airline discount section.
    uses_discount = False
    names_field = None

    payment_type = serializers.ChoiceField(choices=ServiceRequest.PaymentType.choices)
    party_type = serializers.ChoiceField(choices=ServiceRequest.PartyType.choices, required=False, default='client')
    client_id = serializers.UUIDField(required=False, allow_null=True)
    client_name = serializers.CharField(max_length=200, required=False, allow_blank=True, trim_whitespace=True)
    # Cash only: a credit request copies its client's (services.create_request).
    relationship_manager_id = PersonField(people.RELATIONSHIP_MANAGER)
    referrer_id = PersonField(people.REFERRER)

    selling_price = money()
    cost_price = money(required=False, allow_null=True)
    confirm_zero_revenue = serializers.BooleanField(required=False, default=False)

    # Prices are typed in this currency ('' for Naira).
    pricing_currency = currency_field()
    pricing_rate = rate_field()

    # Typed in this currency ('' for Naira).
    amount_paid = money(required=False, allow_null=True)
    payment_currency = currency_field()
    payment_rate = rate_field()
    evidence = EvidenceSerializer(required=False, allow_null=True)
    # Cash received below the selling price (nothing included): why (stage F).
    part_payment_reason = serializers.CharField(required=False, allow_blank=True, max_length=1000, trim_whitespace=True)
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
        # The rate each currency has on this transaction (one rate per currency).
        rates = {}
        pricing_fx = self.check_pricing(data, errors, field_errors, client, rates)
        self.check_revenue(data, errors, pricing_fx)
        self.check_payment(data, errors, field_errors, pricing_fx, rates)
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
        # The two people: picked on a cash form; a credit request takes its
        # client's (copied again under the lock when it is saved).
        relationship_manager = data.pop('relationship_manager_id', None)
        referrer = data.pop('referrer_id', None)
        if payment_type == ServiceRequest.PaymentType.CREDIT:
            relationship_manager = client.relationship_manager if client else None
            referrer = client.referrer if client else None
        data['relationship_manager'], data['referrer'] = relationship_manager, referrer
        if not self.uses_discount:
            data['party_type'] = ServiceRequest.PartyType.CLIENT
        return client

    def check_pricing_currency(self, data, errors, field_errors, client, rates):
        """The pricing currency: a credit client's own, otherwise as chosen."""
        fixed = client.currency if client is not None else None
        return check_currency(
            data, errors, field_errors, 'pricing_currency', 'pricing_rate', rates=rates, fixed=fixed,
            billed=client.name if client is not None else None,
        )

    def check_pricing(self, data, errors, field_errors, client, rates):
        """The selling and cost prices in the pricing currency (the cost worked
        out from the ticket discount when it is used), then in Naira. Returns
        the pricing currency."""
        discount_used, discount_fx, discount_cost = False, None, None
        if self.uses_discount:
            discount_used, discount_fx, discount_cost = check_discount(
                data, errors, field_errors, rates=rates,
                affiliate=data.get('party_type') == ServiceRequest.PartyType.AFFILIATE,
            )
        else:
            data['balance_commission'] = None
        fx = self.check_pricing_currency(data, errors, field_errors, client, rates)
        if discount_used:
            # Locked to the discount: never typed.
            data['cost_price'] = between(discount_cost, discount_fx, fx)
        elif data.get('cost_price') is None and 'cost_price' not in field_errors:
            errors['cost_price'] = 'Cost price is required.'
        selling = data.get('selling_price')
        if selling is not None and selling <= 0:
            errors['selling_price'] = 'Selling price must be more than 0.'
        put_naira(data, errors, fx, ['selling_price', 'cost_price'])
        return fx

    def check_revenue(self, data, errors, fx):
        """Revenue = selling - cost, in the pricing currency and in Naira: negative
        in either is refused, zero in either must be confirmed."""
        data['foreign_revenue'] = None
        selling, cost = data.get('selling_price'), data.get('cost_price')
        if selling is None or cost is None or 'selling_price' in errors or 'cost_price' in errors:
            return
        data['revenue'] = selling - cost
        revenues = [data['revenue']]
        if fx and fx is not INVALID and data.get('foreign_selling_price') is not None and data.get('foreign_cost_price') is not None:
            data['foreign_revenue'] = data['foreign_selling_price'] - data['foreign_cost_price']
            revenues.append(data['foreign_revenue'])
        if any(revenue < 0 for revenue in revenues):
            shown = data['foreign_revenue'] if data['foreign_revenue'] is not None else data['revenue']
            errors['selling_price'] = (
                f'Selling price is below the cost price: revenue would be {money_label(shown, fx)}.'
            )
        elif any(revenue == 0 for revenue in revenues) and not data.get('confirm_zero_revenue'):
            errors['confirm_zero_revenue'] = 'There is no profit on this transaction. Confirm to submit anyway.'

    def check_payment(self, data, errors, field_errors, pricing_fx, rates):
        """Cash: the amount received (in Naira or its own currency) and its
        proof. Less than the selling price, nothing at all included, is a part
        payment: it needs a reason (and then the approvals; stage F). Nothing
        received needs no proof. Credit: nothing is paid."""
        data['part_paid'] = False
        if data.get('payment_type') != ServiceRequest.PaymentType.CASH:
            data['amount_paid'] = data['foreign_amount_paid'] = data['evidence'] = None
            data['payment_currency'], data['payment_rate'] = '', None
            data['part_payment_reason'] = ''
            return
        paid = data.get('amount_paid')
        if paid is not None and paid == 0:
            # Nothing received: no currency and no proof.
            data['payment_currency'], data['payment_rate'] = '', None
            data['foreign_amount_paid'] = data['evidence'] = None
            fx = None
        else:
            fx = check_currency(data, errors, field_errors, 'payment_currency', 'payment_rate', rates=rates)
        short = False
        if paid is None:
            if 'amount_paid' not in field_errors:
                errors['amount_paid'] = 'Amount received is required. Enter 0 if nothing has been paid yet.'
        elif paid < 0:
            errors['amount_paid'] = 'Amount received cannot be negative.'
        elif 'selling_price' not in errors and fx is not INVALID and pricing_fx is not INVALID:
            same = paid > 0 and (fx[0] if fx else None) == (pricing_fx[0] if pricing_fx else None)
            if same:
                selling = data.get('foreign_selling_price') if pricing_fx else data.get('selling_price')
            else:
                selling = data.get('selling_price')
                paid = to_naira(paid, fx)
            short = selling is not None and paid < selling
        if paid is not None and paid > 0 or fx:
            put_naira(data, errors, fx, ['amount_paid'])
        if data.get('amount_paid') and not data.get('evidence') and 'evidence' not in field_errors:
            errors['evidence'] = 'Attach the payment evidence (an image or a PDF).'
        if short:
            data['part_paid'] = True
            if not data.get('part_payment_reason'):
                errors['part_payment_reason'] = (
                    'The amount received is less than the selling price. Say why: a part payment needs a first '
                    "approval and the ED's."
                )
        else:
            data['part_payment_reason'] = ''


class PaymentSerializer(serializers.Serializer):
    """A later payment (stage F): its amount in Naira or another currency with
    its own rate (a later day's), and its proof."""

    amount = money()
    currency = currency_field()
    rate = rate_field()
    evidence = EvidenceSerializer()
    check_only = serializers.BooleanField(required=False, default=False)

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            raise serializers.ValidationError({'non_field_errors': ['Send the payment as an object.']})
        values, field_errors = collect(self, data)
        errors = {}
        fx = check_currency(values, errors, field_errors, 'currency', 'rate', rates={})
        amount = values.get('amount')
        if amount is not None and amount <= 0:
            errors['amount'] = 'The amount must be more than 0.'
        elif fx is not INVALID:
            put_naira(values, errors, fx, ['amount'])
        for field, message in errors.items():
            field_errors.setdefault(field, [message])
        if field_errors:
            raise serializers.ValidationError(field_errors)
        return values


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
    """A package component's own money: its selling and cost prices, typed in
    the package's pricing currency (the cost worked out from the ticket
    discount for flights, whose discount may be in its own currency)."""

    uses_discount = False

    selling_price = money()
    cost_price = money(required=False, allow_null=True)

    def check(self, data, errors, field_errors, *, fx, rates):
        """`fx`: the package's pricing currency (None for Naira)."""
        fields_check = getattr(self, 'fields_check', None)
        if fields_check:
            fields_check(data, errors)
        if self.uses_discount:
            used, discount_fx, discount_cost = check_discount(data, errors, field_errors, rates=rates)
            if used:
                data['cost_price'] = between(discount_cost, discount_fx, fx)
            elif data.get('cost_price') is None and 'cost_price' not in field_errors:
                errors['cost_price'] = 'Cost price is required.'
        else:
            data['balance_commission'] = None
            if data.get('cost_price') is None and 'cost_price' not in field_errors:
                errors['cost_price'] = 'Cost price is required.'
        selling = data.get('selling_price')
        if selling is not None and selling <= 0:
            errors['selling_price'] = 'Selling price must be more than 0.'
        put_naira(data, errors, fx, ['selling_price', 'cost_price'])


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

    def check_pricing(self, data, errors, field_errors, client, rates):
        """The components, each priced in the package's currency; the package's
        prices are their totals (in that currency and in Naira)."""
        fx = self.check_pricing_currency(data, errors, field_errors, client, rates)
        data['balance_commission'] = None
        raw = data.get('components') or []
        if not raw and 'components' not in field_errors:
            errors['components'] = 'Add at least one flight, hotel, visa or other service.'
            return fx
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
            serializer.check(values, own, item_errors, fx=fx, rates=rates)
            if kind == 'ticket' and values.get('pnr'):
                pnr = values['pnr']
                if pnr in pnrs:
                    own['pnr'] = f'Flight {pnrs[pnr] + 1} in this package already uses this PNR.'
                elif PnrClaim.objects.filter(pnr=pnr).exclude(request=self.context.get('editing')).exists():
                    own['pnr'] = 'Another request already uses this PNR.'
                pnrs.setdefault(pnr, index)
            for field, message in own.items():
                item_errors.setdefault(field, [message])
            if item_errors:
                problems[str(index)] = item_errors
            cleaned.append((kind, values))
        if problems:
            errors['components'] = problems
            return fx

        def total(field):
            return sum((values[field] for _kind, values in cleaned), Decimal('0'))

        data['components'] = cleaned
        data['selling_price'], data['cost_price'] = total('selling_price'), total('cost_price')
        foreign = fx and fx is not INVALID
        data['foreign_selling_price'] = total('foreign_selling_price') if foreign else None
        data['foreign_cost_price'] = total('foreign_cost_price') if foreign else None
        # Each price fits, but the package's totals must fit too.
        totals = [data['selling_price'], data['cost_price'], data['foreign_selling_price'] or Decimal('0')]
        if any(value > MAX_MONEY for value in totals):
            errors['components'] = (
                f'The package total is too large: it can be at most {naira(MAX_MONEY)}. Check the prices.'
            )
        return fx


SERIALIZERS['travel_package'] = TravelPackageSerializer
