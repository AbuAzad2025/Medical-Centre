from pathlib import Path

path = Path('tests/unit/test_doctor_wave2.py')
text = path.read_text(encoding='utf-8')
text = text.replace(
    "config_key='doctor_note_templates'",
    "config_key=f'doctor_note_templates_{test_tenant.id}'",
)
path.write_text(text, encoding='utf-8', newline='')
print('patched note template tests')
