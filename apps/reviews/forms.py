from django import forms
from apps.clients.models import Client
from apps.accounts.image_uploads import normalized_jpeg

GOOGLE_REVIEW_URL='https://share.google/hFxS6wqjTxVEqGYGS'

DEFAULT_SUBJECT='Thank you for trusting Pro Legacy Corp — share your experience'
DEFAULT_MESSAGE='Thank you for choosing Pro Legacy Corp for your home improvement project. We appreciate the opportunity to serve you. If you have a moment, we would be grateful for an honest review of your experience. Your feedback helps us improve and helps other homeowners make informed decisions.'

class MultiFileInput(forms.ClearableFileInput):
    allow_multiple_selected=True

class PhotoField(forms.FileField):
    def clean(self,data,initial=None):
        uploads=data if isinstance(data,(tuple,list)) else ([data] if data else [])
        if len(uploads)>3:
            raise forms.ValidationError('Attach up to three photos.')
        return [normalized_jpeg(super(PhotoField,self).clean(upload,initial),max_px=1600) for upload in uploads]

class ReviewRequestForm(forms.Form):
    client=forms.ModelChoiceField(queryset=Client.objects.none())
    subject=forms.CharField(max_length=180,initial=DEFAULT_SUBJECT)
    message=forms.CharField(max_length=4000,widget=forms.Textarea(attrs={'rows':7}),initial=DEFAULT_MESSAGE)
    review_url=forms.URLField(label='Google review link',max_length=1000,initial=GOOGLE_REVIEW_URL,disabled=True,help_text='Fixed company review link. Included automatically in every review request.')
    photos=PhotoField(required=False,widget=MultiFileInput(attrs={'accept':'image/jpeg,image/png,image/webp'}))
    token=forms.CharField(widget=forms.HiddenInput)

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.fields['client'].queryset=Client.objects.filter(is_active=True).exclude(email='').order_by('last_name','first_name')
        self.initial['review_url']=GOOGLE_REVIEW_URL

    def clean_subject(self):
        value=self.cleaned_data['subject']
        if '\n' in value or '\r' in value: raise forms.ValidationError('Invalid email subject.')
        return value

