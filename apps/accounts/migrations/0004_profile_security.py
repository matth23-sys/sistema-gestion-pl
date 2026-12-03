from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [('accounts','0003_alter_user_is_active')]
    operations = [
        migrations.CreateModel(name='UserProfile', fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('avatar',models.BinaryField(blank=True,default=bytes,editable=False)),
            ('user',models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,related_name='personal_profile',to='accounts.user')),
        ]),
        migrations.CreateModel(name='ProfileChallenge', fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('purpose',models.CharField(choices=[('password','Password'),('email','Email')],max_length=12)),
            ('nonce',models.CharField(max_length=64)),('session_binding',models.CharField(max_length=64)),
            ('old_email',models.EmailField(max_length=254)),('new_email',models.EmailField(blank=True,max_length=254)),
            ('old_code_hash',models.CharField(max_length=64)),('new_code_hash',models.CharField(blank=True,max_length=64)),
            ('password_binding',models.CharField(max_length=64)),('created_at',models.DateTimeField()),('expires_at',models.DateTimeField()),
            ('attempts',models.PositiveSmallIntegerField(default=0)),('consumed',models.BooleanField(default=False)),
            ('user',models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,related_name='profile_challenge',to='accounts.user')),
        ]),
    ]
