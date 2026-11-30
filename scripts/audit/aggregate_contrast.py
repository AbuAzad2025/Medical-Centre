import collections
import json
import re

with open('docs/PAGE_AUDIT/final_exhaustive_audit.json', encoding='utf-8') as fh:
    data = json.load(fh)
counts = collections.Counter()
for defect in data['defects']:
    if defect['type'] == 'low_contrast_text':
        for cls in re.findall(r'"cls": "([^"]*)"', defect['detail']):
            counts[cls] += 1
for cls, count in counts.most_common(20):
    print(count, repr(cls))
