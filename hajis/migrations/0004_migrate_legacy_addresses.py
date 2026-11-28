"""Safe data migration preserving legacy full_address values into structured address fields."""
from django.db import migrations


def migrate_legacy_addresses(apps, schema_editor):
    Haji = apps.get_model('hajis', 'Haji')
    for h in Haji.objects.all():
        if h.full_address and not h.street_building:
            h.street_building = h.full_address[:200]
            if not h.country:
                h.country = 'India'
            h.save(update_fields=['street_building', 'country'])


def reverse_noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('hajis', '0003_haji_aadhaar_linked_status_haji_area_locality_and_more'),
    ]

    operations = [
        migrations.RunPython(migrate_legacy_addresses, reverse_noop),
    ]
