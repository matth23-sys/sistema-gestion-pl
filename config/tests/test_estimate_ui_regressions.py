from django.test import SimpleTestCase
from django.template.loader import get_template
from pathlib import Path
from django.conf import settings

class EstimateUIRegressions(SimpleTestCase):
    def test_delete_line_control_has_management_form(self):
        source = get_template('estimates/form.html').template.source
        self.assertIn('data-remove-line', source)
        self.assertIn('lines.management_form', source)
        script = Path(settings.BASE_DIR, 'static', 'js', 'commercial_forms.js').read_text(encoding='utf-8')
        self.assertIn("deleteField.checked = true", script)
        self.assertIn('template.content.cloneNode(true)', script)

    def test_pdf_has_compact_header_and_address(self):
        source = get_template('pdf/estimate.html').template.source
        self.assertIn('margin: 11mm 15mm', source)
        self.assertIn('Address</td>', source)
        self.assertIn('photo.image', source)

    def test_email_has_no_hardcoded_review_count(self):
        source = get_template('emails/estimate_sent.html').template.source
        self.assertNotIn('125 Google reviews', source)
        self.assertIn('YOUR ESTIMATE IS ATTACHED', source)
