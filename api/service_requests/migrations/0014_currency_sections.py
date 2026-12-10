"""Currency per section (team review of 2026-12-07): the discount, the pricing
and the cash payment can each be in another currency, with its own rate.

Additive only. The old "amount in other currency" columns keep their names in
the database and are renamed in the model alone (no SQL): foreign_currency and
exchange_rate become the pricing currency and rate, foreign_amount the selling
price in that currency.
"""

from django.db import migrations, models


def money(**kwargs):
    return models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True, **kwargs)


def rate():
    return models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True)


def currency():
    return models.CharField(max_length=3, blank=True, default='', db_default='')


class Migration(migrations.Migration):

    dependencies = [
        ('service_requests', '0013_export_audiences'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.RenameField('servicerequest', 'foreign_currency', 'pricing_currency'),
                migrations.AlterField(
                    'servicerequest', 'pricing_currency',
                    models.CharField(max_length=3, blank=True, db_column='foreign_currency'),
                ),
                migrations.RenameField('servicerequest', 'exchange_rate', 'pricing_rate'),
                migrations.AlterField(
                    'servicerequest', 'pricing_rate',
                    models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True, db_column='exchange_rate'),
                ),
                migrations.RenameField('servicerequest', 'foreign_amount', 'foreign_selling_price'),
                migrations.AlterField('servicerequest', 'foreign_selling_price', money(db_column='foreign_amount')),
                migrations.RenameField('packagecomponent', 'foreign_amount', 'foreign_selling_price'),
                migrations.AlterField('packagecomponent', 'foreign_selling_price', money(db_column='foreign_amount')),
            ],
        ),
        migrations.AddField('servicerequest', 'foreign_cost_price', money()),
        migrations.AddField('servicerequest', 'foreign_revenue', money()),
        migrations.AddField('servicerequest', 'payment_currency', currency()),
        migrations.AddField('servicerequest', 'payment_rate', rate()),
        migrations.AddField('servicerequest', 'foreign_amount_paid', money()),
        migrations.AddField('ticketdetails', 'discount_currency', currency()),
        migrations.AddField('ticketdetails', 'discount_rate', rate()),
        migrations.AddField('ticketdetails', 'foreign_published_fare', money()),
        migrations.AddField('ticketdetails', 'foreign_net_commission', money()),
        migrations.AddField('ticketdetails', 'foreign_commission_given', money()),
        migrations.AddField('ticketdetails', 'foreign_balance_commission', money()),
        migrations.AddField('packagecomponent', 'foreign_cost_price', money()),
    ]
