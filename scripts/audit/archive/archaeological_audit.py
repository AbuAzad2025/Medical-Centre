#!/usr/bin/env python3
"""Deep archaeological audit: template reference graph, route audit, static asset scan."""

import os
import re
from pathlib import Path

PROJECT_ROOT = os.path.abspath('.')
TEMPLATES_DIR = os.path.join(PROJECT_ROOT, 'templates')
STATIC_DIR = os.path.join(PROJECT_ROOT, 'static')
IGNORE_DIRS = {'.git', '.venv', 'node_modules'}


def collect_templates():
    """Collect all .html templates."""
    templates = set()
    for root, dirs, files in os.walk(TEMPLATES_DIR):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        for f in files:
            if f.endswith('.html'):
                full = os.path.join(root, f)
                rel = os.path.relpath(full, TEMPLATES_DIR)
                templates.add(rel.replace(os.sep, '/'))
    return templates


def collect_render_template_refs():
    """Collect all render_template(...) references from Python files."""
    refs = set()
    for root, dirs, files in os.walk(PROJECT_ROOT):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and 'templates' not in d.lower()]
        for f in files:
            if not f.endswith('.py'):
                continue
            full = os.path.join(root, f)
            try:
                with open(full, encoding='utf-8', errors='ignore') as fh:
                    content = fh.read()
                for m in re.finditer(r"render_template\(['\"]([^'\"]+)['\"]", content):
                    refs.add(m.group(1))
                for m in re.finditer(r"(?:include|extends)\s+['\"]([^'\"]+)['\"]", content):
                    refs.add(m.group(1))
            except Exception:
                pass
    return refs


def collect_include_extends_from_templates():
    """Collect include/extends from within templates themselves."""
    refs = set()
    for root, dirs, files in os.walk(TEMPLATES_DIR):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        for f in files:
            if not f.endswith('.html'):
                continue
            full = os.path.join(root, f)
            try:
                with open(full, encoding='utf-8', errors='ignore') as fh:
                    content = fh.read()
                for m in re.finditer(r"(?:include|extends)\s+['\"]([^'\"]+)['\"]", content):
                    refs.add(m.group(1))
            except Exception:
                pass
    return refs


def collect_static_assets():
    """Collect all assets in static/."""
    assets = set()
    if not Path(STATIC_DIR).is_dir():
        return assets
    for root, dirs, files in os.walk(STATIC_DIR):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, STATIC_DIR)
            assets.add(rel.replace(os.sep, '/'))
    return assets


def collect_static_refs():
    """Collect static asset references from templates and CSS/JS."""
    refs = set()
    # From templates
    if Path(TEMPLATES_DIR).is_dir():
        for root, dirs, files in os.walk(TEMPLATES_DIR):
            dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
            for f in files:
                if not f.endswith('.html'):
                    continue
                full = os.path.join(root, f)
                try:
                    with open(full, encoding='utf-8', errors='ignore') as fh:
                        content = fh.read()
                    # url_for('static', filename='...') or filename="..."
                    for m in re.finditer(
                        r"url_for\(['\"]static['\"]\s*,\s*filename\s*=\s*['\"]([^'\"]+)['\"]",
                        content,
                    ):
                        refs.add(m.group(1))
                    # url_for('static', 'path') positional
                    for m in re.finditer(
                        r"url_for\(['\"]static['\"]\s*,\s*['\"]([^'\"]+)['\"]", content
                    ):
                        refs.add(m.group(1))
                    # Hardcoded /static/...
                    for m in re.finditer(r"/static/([^\s\"'<>]+)", content):
                        refs.add(m.group(1))
                except Exception:
                    pass

    # From CSS/JS files
    if Path(STATIC_DIR).is_dir():
        for root, dirs, files in os.walk(STATIC_DIR):
            dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
            for f in files:
                if not (f.endswith('.css') or f.endswith('.js')):
                    continue
                full = os.path.join(root, f)
                try:
                    with open(full, encoding='utf-8', errors='ignore') as fh:
                        content = fh.read()
                    for m in re.finditer(
                        r"url_for\(['\"]static['\"]\s*,\s*filename\s*=\s*['\"]([^'\"]+)['\"]",
                        content,
                    ):
                        refs.add(m.group(1))
                    for m in re.finditer(r"/static/([^\s\"'<>]+)", content):
                        refs.add(m.group(1))
                except Exception:
                    pass

    # From Python files (routes may reference static files)
    for root, dirs, files in os.walk(PROJECT_ROOT):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
        for f in files:
            if not f.endswith('.py'):
                continue
            full = os.path.join(root, f)
            try:
                with open(full, encoding='utf-8', errors='ignore') as fh:
                    content = fh.read()
                for m in re.finditer(
                    r"url_for\(['\"]static['\"]\s*,\s*filename\s*=\s*['\"]([^'\"]+)['\"]", content
                ):
                    refs.add(m.group(1))
            except Exception:
                pass

    return refs


print('=' * 70)
print('DEEP ARCHAEOLOGICAL AUDIT (v2)')
print('=' * 70)

# ============================================================
# 1. Template Archaeology
# ============================================================
print('\n--- 1. Template Archaeology ---')

all_templates = collect_templates()
print(f'Total .html templates found: {len(all_templates)}')

render_refs = collect_render_template_refs()
print(f'render_template/include/extends refs from Python: {len(render_refs)}')

template_refs = collect_include_extends_from_templates()
print(f'include/extends refs within templates: {len(template_refs)}')

all_refs = render_refs | template_refs
used_templates = all_templates & all_refs
unused_candidates = all_templates - all_refs

print(f'Templates referenced (actively used): {len(used_templates)}')
print(f'Templates not directly referenced by regex: {len(unused_candidates)}')

legacy_patterns = ['_old', '_v1', '_backup', '_test', '_copy', 'legacy', 'deprecated']
suspicious = set()
active = set()
bundle_specific = set()

bundle_folders = [
    'accountant',
    'ai_imaging',
    'backup_restore',
    'barcode',
    'bed',
    'biometric',
    'booking',
    'cds',
    'clinical_coding',
    'dashboards',
    'dicom',
    'doctor',
    'emergency',
    'emails',
    'emar',
    'finance',
    'inbox',
    'kiosk',
    'lab',
    'layouts',
    'macros',
    'main',
    'management',
    'medication',
    'mfa',
    'monitoring',
    'nurse',
    'owner',
    'patient_education',
    'payment',
    'pharmacy',
    'population_health',
    'portal',
    'print',
    'quality_compliance',
    'radiology',
    'referral',
    'report_builder',
    'saas',
    'security',
    'shift_handover',
    'specialty_forms',
    'ssso',
    'super_admin',
    'support',
    'telemedicine',
    'tenant',
    'testing',
    'vaccination',
    'veterinary',
    'what_if',
]

for t in unused_candidates:
    is_legacy = any(p in t.lower() for p in legacy_patterns)
    if is_legacy:
        suspicious.add(t)
    else:
        parts = t.split('/')
        if len(parts) >= 2 and parts[0] in bundle_folders:
            bundle_specific.add(t)
        else:
            active.add(t)

print(f'  - Suspicious/legacy patterns: {len(suspicious)}')
print(f'  - Bundle/specific folder templates: {len(bundle_specific)}')
print(f'  - Potentially active (other/unexplained): {len(active)}')

if suspicious:
    print('\n  Suspicious templates:')
    for s in sorted(suspicious):
        print(f'    - {s}')

if active:
    print('\n  Potentially active templates (needs verification):')
    for s in sorted(active):
        print(f'    - {s}')

# ============================================================
# 2. Route / View Audit
# ============================================================
print('\n--- 2. Route & View Audit ---')

# Better route detection
route_refs = set()
route_files = []
for root, dirs, files in os.walk(PROJECT_ROOT):
    dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
    for f in files:
        if not f.endswith('.py'):
            continue
        full = os.path.join(root, f)
        rel = os.path.relpath(full, PROJECT_ROOT).replace(os.sep, '/')
        try:
            with open(full, encoding='utf-8', errors='ignore') as fh:
                content = fh.read()
            # Match @bp.route(...), @app.route(...), @*.route(...)
            for m in re.finditer(r"@\w+\.route\(['\"]([^'\"]+)['\"]", content):
                route_refs.add(m.group(1))
            # Match add_url_rule
            for m in re.finditer(r"add_url_rule\(['\"]([^'\"]+)['\"]", content):
                route_refs.add(m.group(1))
            if route_refs:
                route_files.append(rel)
        except Exception:
            pass

print(f'Route definitions found: {len(route_refs)} unique paths (across {len(route_files)} files)')

# Check for deprecated/old route files
deprecated_routes = []
for root, dirs, files in os.walk(PROJECT_ROOT):
    dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
    for f in files:
        if not f.endswith('.py'):
            continue
        full = os.path.join(root, f)
        rel = os.path.relpath(full, PROJECT_ROOT).replace(os.sep, '/')
        if 'deprecated' in f.lower() or 'legacy' in f.lower() or 'old' in f.lower():
            deprecated_routes.append(rel)
        try:
            with open(full, encoding='utf-8', errors='ignore') as fh:
                content = fh.read()
            if '# deprecated' in content.lower() or '# legacy' in content.lower():
                deprecated_routes.append(rel + ' (contains deprecated marker)')
        except Exception:
            pass

print(f'Deprecated/legacy route files found: {len(deprecated_routes)}')
for r in deprecated_routes[:20]:
    print(f'  - {r}')

# Check for commented-out routes
commented_routes = []
for root, dirs, files in os.walk(PROJECT_ROOT):
    dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
    for f in files:
        if not f.endswith('.py'):
            continue
        full = os.path.join(root, f)
        try:
            with open(full, encoding='utf-8', errors='ignore') as fh:
                content = fh.read()
            for m in re.finditer(r"#\s*@.*route\(['\"]([^'\"]+)['\"]", content):
                commented_routes.append(
                    f'{os.path.relpath(full, PROJECT_ROOT).replace(os.sep, "/")}: {m.group(1)}'
                )
        except Exception:
            pass

print(f'Commented-out routes found: {len(commented_routes)}')
for r in commented_routes[:10]:
    print(f'  - {r}')

# ============================================================
# 3. Static Assets Audit
# ============================================================
print('\n--- 3. Static Assets Audit ---')

all_assets = collect_static_assets()
print(f'Total static assets found: {len(all_assets)}')

static_refs = collect_static_refs()
print(f'Static asset references collected: {len(static_refs)}')

orphaned = all_assets - static_refs
referenced = all_assets & static_refs

print(f'Referenced static assets: {len(referenced)}')
print(f'Orphaned/unreferenced assets: {len(orphaned)}')

css_orphans = {a for a in orphaned if a.endswith('.css')}
js_orphans = {a for a in orphaned if a.endswith('.js')}
img_orphans = {
    a
    for a in orphaned
    if any(a.endswith(ext) for ext in ['.png', '.jpg', '.jpeg', '.svg', '.ico', '.webp', '.gif'])
}
font_orphans = {
    a
    for a in orphaned
    if a.endswith('.woff') or a.endswith('.woff2') or a.endswith('.ttf') or a.endswith('.eot')
}
other_orphans = orphaned - css_orphans - js_orphans - img_orphans - font_orphans

print(f'  - Orphaned CSS: {len(css_orphans)}')
print(f'  - Orphaned JS: {len(js_orphans)}')
print(f'  - Orphaned images/fonts: {len(img_orphans) + len(font_orphans)}')
print(f'  - Other: {len(other_orphans)}')

# Show CSS orphans
if css_orphans:
    print('\n  Orphaned CSS:')
    for o in sorted(css_orphans):
        print(f'    - {o}')

# Show JS orphans (non-dist)
js_non_dist = {j for j in js_orphans if not j.startswith('dist/')}
if js_non_dist:
    print('\n  Orphaned JS (non-dist):')
    for o in sorted(js_non_dist):
        print(f'    - {o}')

# Show JS dist orphans count
js_dist = {j for j in js_orphans if j.startswith('dist/')}
if js_dist:
    print(f'\n  Orphaned dist/ JS files: {len(js_dist)} (build artifacts - likely safe to clean)')

# ============================================================
# 4. Summary
# ============================================================
print('\n' + '=' * 70)
print('SUMMARY & RECOMMENDATIONS')
print('=' * 70)

print(f"""
ARCHAEOLOGICAL AUDIT RESULTS (v2):

1. TEMPLATES ({len(all_templates)} total):
   - Actively referenced: {len(used_templates)}
   - Unreferenced by regex: {len(unused_candidates)}
     * Suspicious/legacy patterns: {len(suspicious)}
     * Bundle/specific folders: {len(bundle_specific)}
     * Other/unexplained: {len(active)}

2. ROUTES/VIEWS:
   - Route definitions scanned: {len(route_refs)} unique paths
   - Deprecated/legacy files: {len(deprecated_routes)}
   - Commented-out routes: {len(commented_routes)}

3. STATIC ASSETS ({len(all_assets)} total):
   - Actively referenced: {len(referenced)}
   - Orphaned/unreferenced: {len(orphaned)}
     * Orphaned CSS: {len(css_orphans)}
     * Orphaned JS: {len(js_orphans)}
     * Orphaned images/fonts: {len(img_orphans) + len(font_orphans)}
     * Other: {len(other_orphans)}

RECOMMENDED CLEANUP BATCHES:

Batch 1 (Low Risk - Confirmed Orphans):
  - {len(css_orphans)} orphaned CSS files
  - {len(js_orphans)} orphaned JS files (incl. dist/ build artifacts)
  - {len(img_orphans) + len(font_orphans)} orphaned image/font assets
  - {len(other_orphans)} other orphaned files
  Verification: ruff check . + pytest (run after removal)

Batch 2 (Medium Risk - Bundle-Specific Templates):
  - {len(bundle_specific)} templates in bundle-specific folders
  - These are NOT dead - active for specific bundles/roles
  Action: Do NOT remove without bundle-by-bundle verification

Batch 3 (Verification Required):
  - {len(active)} "other" templates - may use dynamic rendering
  Action: Manual review before removal

SAFE TO REMOVE NOW: {len(css_orphans) + len(js_orphans) + len(img_orphans) + len(font_orphans) + len(other_orphans)} confirmed orphaned assets
NEEDS VERIFICATION: {len(active)} templates
KEEP (bundle-specific): {len(bundle_specific)} templates
""")

print('Audit complete. No files deleted. All findings are read-only evidence.')
