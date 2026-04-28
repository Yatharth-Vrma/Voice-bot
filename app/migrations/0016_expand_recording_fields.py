from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("app", "0015_incominglead_campaign_source_pubsubevent"),
    ]

    operations = [
        migrations.AlterField(
            model_name="postcalldetails",
            name="s3_key",
            field=models.CharField(blank=True, default="", max_length=2048),
        ),
        migrations.AlterField(
            model_name="callresult",
            name="recording_url",
            field=models.CharField(blank=True, max_length=2048, null=True),
        ),
    ]

