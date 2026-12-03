from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('repairs', '0024_repairorder_label_print_mark'),
    ]

    operations = [
        migrations.CreateModel(
            name='DoneWork',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('phone_model', models.CharField(max_length=200, verbose_name='Telefon modeli')),
                ('work_done', models.CharField(max_length=300, verbose_name='Tuzaldi')),
                ('price', models.DecimalField(blank=True, decimal_places=0, max_digits=12, null=True, verbose_name="Narxi (so'm)")),
                ('source', models.CharField(choices=[('manual', 'Sayt'), ('telegram', 'Telegram')], default='manual', max_length=20)),
                ('raw_text', models.TextField(blank=True, verbose_name='Asl matn')),
                ('telegram_user_id', models.BigIntegerField(blank=True, null=True)),
                ('telegram_message_id', models.BigIntegerField(blank=True, null=True, unique=True)),
                ('created_at', models.DateTimeField(auto_now_add=True, db_index=True, verbose_name='Vaqt')),
                ('shop', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='done_works', to='repairs.shop')),
            ],
            options={
                'verbose_name': 'Qilingan ish',
                'verbose_name_plural': 'Qilingan ishlar',
                'ordering': ['-created_at'],
            },
        ),
    ]
