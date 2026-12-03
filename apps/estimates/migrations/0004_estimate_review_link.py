from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('estimates', '0003_discount_percent'),
        ('documents', '0001_initial'),
    ]

    operations = [
        migrations.AlterField(
            model_name='estimate',
            name='status',
            field=models.CharField(
                max_length=30,
                default='draft',
                choices=[
                    ('draft', 'Draft'),
                    ('sent', 'Sent'),
                    ('changes_requested', 'Changes requested'),
                    ('accepted', 'Accepted'),
                    ('declined', 'Declined'),
                    ('expired', 'Expired'),
                ],
            ),
        ),
        migrations.CreateModel(
            name='EstimateReviewLink',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('token_digest', models.CharField(max_length=64, unique=True, db_index=True)),
                ('recipient_email', models.EmailField(max_length=254)),
                ('expires_at', models.DateTimeField()),
                ('is_active', models.BooleanField(default=False)),
                ('decision', models.CharField(
                    max_length=20,
                    blank=True,
                    choices=[
                        ('approved', 'Approved'),
                        ('changes', 'Changes requested'),
                    ],
                )),
                ('change_request', models.TextField(blank=True)),
                ('responded_at', models.DateTimeField(null=True, blank=True)),
                ('notification_sent_at', models.DateTimeField(null=True, blank=True)),
                ('notification_error', models.TextField(blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('estimate', models.ForeignKey(
                    to='estimates.estimate',
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='review_links',
                )),
                ('pdf_document', models.ForeignKey(
                    to='documents.estimatedocument',
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name='review_links',
                )),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
    ]