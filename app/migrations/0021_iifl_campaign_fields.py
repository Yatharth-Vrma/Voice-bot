from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('app', '0020_add_s3_key_to_urlshortener'),
    ]

    operations = [
        migrations.AddField(
            model_name='incominglead',
            name='unique_id',
            field=models.CharField(blank=True, db_index=True, max_length=255, null=True),
        ),
        migrations.AddField(
            model_name='incominglead',
            name='company',
            field=models.CharField(blank=True, default='ipv', db_index=True, max_length=100),
        ),
        migrations.AddField(
            model_name='callresult',
            name='site_visit_agreed',
            field=models.BooleanField(blank=True, null=True),
        ),
    ]
