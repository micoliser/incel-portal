"""Credit and cash client import from a spreadsheet (.xlsx or .csv).

Each kind of client (`CREDIT`, `CASH`) has its own columns, rules, defaults
and tables; everything below takes the kind (credit when not given).

`analyse()` checks a file without saving anything, in the order the uploader
sees it:

1. Columns: every required column must be there (headers match ignoring case,
   extra spaces, underscores and hyphens). Missing or repeated columns reject
   the file.
2. Rows: every field of every row is validated; any error rejects the file.
3. Review (only when 1 and 2 pass): notices to confirm (unrecognised columns,
   defaults for missing Status/Currency/Credit Utilization, an Available
   Balance column that is ignored, clients over their limit) and duplicate
   groups, each needing a decision.

`apply()` re-runs the analysis on the same file and saves it all at once with
the uploader's decisions, or nothing.
"""

import csv
import hashlib
import io
import json
import re
import zipfile
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.db.models.functions import Lower

from . import people
from .models import (
    CashClient, CashClientChange, CashClientImport, CreditClient, CreditClientChange, CreditClientImport, Currency,
)
from .validation import CASH_CLEANERS, CLEANERS, FieldError

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLUMNS = 100
# An .xlsx is a zip: 5 MB of it can unpack to far more. Refuse a workbook whose
# contents are bigger than this once unpacked (a real 5000-row file is a few MB).
MAX_XLSX_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_XLSX_ENTRIES = 500

# (field, header in the template, required)
COLUMNS = [
    ('name', 'Name', True),
    ('tin', 'TIN', False),
    ('contact_person', 'Contact Person', True),
    ('phone', 'Phone', True),
    ('email', 'Email', True),
    ('address', 'Address', True),  # required for credit clients since 2026-12-18
    ('credit_limit', 'Credit Limit', True),
    ('credit_days', 'Credit Days', True),
    ('credit_utilization', 'Credit Utilization', False),
    ('currency', 'Currency', False),
    ('status', 'Status', False),
    ('notes', 'Notes', False),
    ('relationship_manager', 'Relationship Manager', False),
    ('referrer', 'Referrer', False),
]
# The field rules, plus the two people, found by their email.
PEOPLE_CLEANERS = {
    'relationship_manager': people.clean_relationship_manager_email,
    'referrer': people.clean_referrer_email,
}
PEOPLE_FIELDS = ('relationship_manager', 'referrer')
HEADER_LABELS = {field: header for field, header, _required in COLUMNS}
# Missing columns that get a value for new clients (and are flagged for confirmation).
DEFAULTS = {
    'status': (CreditClient.Status.ACTIVE, 'Active'),
    'currency': (Currency.NGN, 'NGN'),
    'credit_utilization': (Decimal('0.00'), '0'),
}
AVAILABLE_BALANCE = 'available balance'

COMMON_RULES = {
    'name': 'Unique. At most 200 characters.',
    'tin': 'Optional. 8 to 15 digits, optionally a hyphen and 4 digits (12345678-0001). Unique when given.',
    'address': 'At most 500 characters.',
    'status': 'Active or Inactive. Left out: Active for new clients.',
    'notes': 'At most 2000 characters.',
    'relationship_manager': 'Optional. The email of a member of Sales who manages the client.',
    'referrer': 'Optional. The email of the member of staff who introduced the client.',
}


class Kind:
    """One kind of client the import handles: its columns, rules and tables."""

    def __init__(self, *, model, change_model, import_model, columns, cleaners, defaults, credit, title, rules):
        self.model, self.change_model, self.import_model = model, change_model, import_model
        self.columns = columns
        self.cleaners = {**cleaners, **PEOPLE_CLEANERS}
        self.defaults = defaults
        self.credit = credit  # credit figures: currency changes, utilization and limit notices
        self.title = title
        self.rules = rules
        self.labels = {field: header for field, header, _required in columns}
        self.required = [field for field, _header, required in columns if required]
        self.by_header = {normalise_header(header): field for field, header, _required in columns}


CASH_COLUMNS = [
    ('name', 'Name', True),
    ('tin', 'TIN', False),
    ('contact_person', 'Contact Person', False),
    ('phone', 'Phone', False),
    ('email', 'Email', False),
    ('address', 'Address', False),
    ('status', 'Status', False),
    ('notes', 'Notes', False),
    ('relationship_manager', 'Relationship Manager', False),
    ('referrer', 'Referrer', False),
]


class ImportFileError(Exception):
    """The file cannot be read at all (wrong type, too big, not a spreadsheet)."""


class ImportNotReady(Exception):
    """Confirming is refused: errors remain, or a decision is missing or invalid."""


def normalise_header(value):
    text = '' if value is None else str(value)
    return re.sub(r'\s+', ' ', re.sub(r'[_\-]', ' ', text)).strip().lower()


CREDIT = Kind(
    model=CreditClient, change_model=CreditClientChange, import_model=CreditClientImport, columns=COLUMNS,
    cleaners=CLEANERS, defaults=DEFAULTS, credit=True, title='Credit clients',
    rules={
        **COMMON_RULES,
        'contact_person': 'At most 150 characters.',
        'phone': '7 to 15 digits; +, spaces, hyphens and brackets allowed.',
        'email': 'A valid email address.',
        'address': 'Required. At most 500 characters.',
        'credit_limit': 'An amount above 0, at most 2 decimal places. No currency symbol.',
        'credit_days': 'A whole number of days, 0 or more.',
        'credit_utilization': 'Amount already used, 0 or more. Left out: 0 for new clients.',
        'currency': ', '.join(Currency.values) + '. Left out: NGN for new clients.',
    },
)
CASH = Kind(
    model=CashClient, change_model=CashClientChange, import_model=CashClientImport, columns=CASH_COLUMNS,
    cleaners=CASH_CLEANERS, defaults={'status': DEFAULTS['status']}, credit=False, title='Cash clients',
    rules={
        **COMMON_RULES,
        'contact_person': 'Optional. At most 150 characters.',
        'phone': 'Optional. 7 to 15 digits; +, spaces, hyphens and brackets allowed.',
        'email': 'Optional. A valid email address.',
        'address': 'Optional. At most 500 characters.',
    },
)


# Reading -------------------------------------------------------------------

def _check_unpacked_size(data):
    """Refuse a workbook built to unpack into far more than it looks (a zip bomb),
    before openpyxl reads any of it into memory."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, ValueError):
        raise ImportFileError('This file could not be read as an Excel workbook (.xlsx).')
    if len(entries) > MAX_XLSX_ENTRIES or sum(entry.file_size for entry in entries) > MAX_XLSX_UNPACKED_BYTES:
        raise ImportFileError(
            'This workbook is too large once opened. Copy just the client rows into a new workbook and upload that.'
        )


def _read_xlsx(data):
    from openpyxl import load_workbook

    _check_unpacked_size(data)
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise ImportFileError('This file could not be read as an Excel workbook (.xlsx).')
    try:
        sheet = workbook.worksheets[0]
        rows = []
        # Only the columns and rows an import can use: a sheet that claims to be
        # 16,384 columns wide is not padded out to that.
        declared = sheet.max_column or 0
        width = min(declared, MAX_COLUMNS + 1) if declared > 0 else MAX_COLUMNS + 1
        for row in sheet.iter_rows(max_col=width, max_row=MAX_ROWS + 3, values_only=True):
            if len(rows) > MAX_ROWS + 1:
                raise ImportFileError(f'The file has more than {MAX_ROWS} rows. Split it into smaller files.')
            cells = list(row)
            while cells and cells[-1] is None:  # empty cells at the end say nothing
                cells.pop()
            rows.append(cells)
        if rows:
            # The header as wide as the widest row, so data under a column with no
            # name is still noticed.
            widest = max(len(row) for row in rows)
            rows[0].extend([None] * (widest - len(rows[0])))
        return rows
    finally:
        workbook.close()


def _read_csv(data):
    try:
        text = data.decode('utf-8-sig')
    except UnicodeDecodeError:
        raise ImportFileError('This CSV file is not UTF-8 text. Save it as "CSV UTF-8" and upload it again.')
    rows = []
    for row in csv.reader(io.StringIO(text)):
        if len(rows) > MAX_ROWS + 1:
            raise ImportFileError(f'The file has more than {MAX_ROWS} rows. Split it into smaller files.')
        rows.append(row[:MAX_COLUMNS + 1])
    return rows


def read_file(upload):
    name = (getattr(upload, 'name', '') or '').strip()
    lowered = name.lower()
    if upload.size > MAX_FILE_BYTES:
        raise ImportFileError('The file is larger than 5 MB.')
    data = upload.read()
    if lowered.endswith('.xlsx'):
        return _read_xlsx(data)
    if lowered.endswith('.csv'):
        return _read_csv(data)
    if lowered.endswith('.xls'):
        raise ImportFileError('Old Excel files (.xls) are not supported. Save it as .xlsx and upload it again.')
    raise ImportFileError('Upload an Excel (.xlsx) or CSV (.csv) file.')


def _blank(cell):
    return cell is None or (isinstance(cell, str) and not cell.strip())


# Analysis ------------------------------------------------------------------

def _money_text(value):
    return f'{value:.2f}' if isinstance(value, Decimal) else value


def client_values(client):
    """Every imported field of a client (either kind), as text, in column order."""
    kind = CASH if isinstance(client, CashClient) else CREDIT
    return {
        field: _person_text(getattr(client, field)) if field in PEOPLE_FIELDS else _money_text(getattr(client, field))
        for field, _header, _required in kind.columns
    }


def _person_text(person):
    """A person as the import and the history show them: their email."""
    return person.email if person is not None else ''


def _row_values(values):
    return {
        field: _person_text(value) if field in PEOPLE_FIELDS else _money_text(value)
        for field, value in values.items()
    }


def _name_key(name):
    # The same folding as the database's Lower(), which the unique constraint uses.
    return name.lower()


class Analysis:
    def __init__(self, file_name, kind=None):
        self.file_name = file_name
        self.kind = kind or CREDIT
        self.column_errors = []
        self.row_errors = []
        self.unrecognised = []
        self.present = set()
        self.rows = []  # [(row number, {field: cleaned value})]
        self.groups = []
        self.grouped_rows = {}  # row number -> group id
        self.existing = {}  # client id -> CreditClient
        self.notices = []

    @property
    def has_errors(self):
        return bool(self.column_errors or self.row_errors)

    def as_dict(self):
        result = {
            'file_name': self.file_name,
            'column_errors': self.column_errors,
            'row_errors': self.row_errors,
            'can_import': not self.has_errors,
            'notices': [],
            'duplicates': [],
            'rows': [],
            'summary': {'rows': len(self.rows), 'new': 0, 'duplicate_groups': 0},
        }
        if self.has_errors:
            return result
        result['notices'] = self.notices
        result['duplicates'] = [
            {
                'id': group['id'],
                'reason': group['reason'],
                'rows': [{'row': number, 'values': _row_values(values)} for number, values in group['rows']],
                'existing': (
                    {'id': str(group['existing'].id), 'values': client_values(group['existing'])}
                    if group['existing'] else None
                ),
            }
            for group in self.groups
        ]
        result['rows'] = [
            {'row': number, 'values': _row_values(values), 'duplicate_group': self.grouped_rows.get(number)}
            for number, values in self.rows
        ]
        result['fingerprint'] = fingerprint(self)
        result['summary'] = {
            'rows': len(self.rows),
            'new': sum(1 for number, _values in self.rows if number not in self.grouped_rows),
            'duplicate_groups': len(self.groups),
        }
        return result


def analyse(upload, kind=None):
    kind = kind or CREDIT
    analysis = Analysis(getattr(upload, 'name', '') or 'upload', kind)
    table = read_file(upload)
    if not table or all(_blank(cell) for cell in table[0]):
        analysis.column_errors.append('The first row must hold the column names. It is empty.')
        return analysis

    header = table[0]
    if len(header) > MAX_COLUMNS:
        raise ImportFileError(f'The file has more than {MAX_COLUMNS} columns.')
    data_rows = [(index + 2, row) for index, row in enumerate(table[1:]) if not all(_blank(cell) for cell in row)]

    # 1. Columns.
    columns = {}  # field -> column index
    seen = {}
    for index, raw in enumerate(header):
        name = normalise_header(raw)
        if not name:
            if any(index < len(row) and not _blank(row[index]) for _number, row in data_rows):
                analysis.unrecognised.append(f'Column {index + 1} (no name)')
            continue
        if name in seen:
            analysis.column_errors.append(f'The column "{str(raw).strip()}" appears more than once.')
            continue
        seen[name] = index
        field = kind.by_header.get(name)
        if field:
            columns[field] = index
        elif name == AVAILABLE_BALANCE and kind.credit:
            analysis.present.add('available_balance')
        else:
            analysis.unrecognised.append(str(raw).strip())
    missing = [kind.labels[field] for field in kind.required if field not in columns]
    if missing:
        analysis.column_errors.append('Required columns are missing: ' + ', '.join(missing) + '.')
    if not data_rows and not analysis.column_errors:
        analysis.column_errors.append('The file has column names but no clients.')
    analysis.present.update(columns)
    if analysis.column_errors:
        return analysis

    # 2. Rows.
    for number, row in data_rows:
        values = {}
        for field, index in columns.items():
            cell = row[index] if index < len(row) else None
            try:
                values[field] = kind.cleaners[field](cell)
            except FieldError as error:
                analysis.row_errors.append({
                    'row': number, 'field': field, 'column': kind.labels[field], 'message': str(error),
                })
        analysis.rows.append((number, values))
    if analysis.row_errors:
        return analysis

    _find_duplicates(analysis)
    if analysis.row_errors:
        return analysis
    if kind.credit:
        _check_currency_changes(analysis)
    if analysis.row_errors:
        return analysis
    _build_notices(analysis)
    return analysis


def _check_currency_changes(analysis):
    """A row may not change an existing client's currency while that is not allowed
    (open requests, or a utilization in the old currency the row does not replace)."""
    for number, values in analysis.rows:
        existing = _existing_for_row(analysis, number)
        if existing is None or 'currency' not in values or values['currency'] == existing.currency:
            continue
        problem = existing.currency_change_problem(sets_utilization='credit_utilization' in values)
        if problem:
            analysis.row_errors.append({
                'row': number, 'field': 'currency', 'column': HEADER_LABELS['currency'],
                'message': f'"{existing.name}" is {existing.currency}. {problem}',
            })


def _find_duplicates(analysis):
    """Group rows that share a name or TIN with each other or with an existing client."""
    names = {_name_key(values['name']) for _number, values in analysis.rows}
    # A blank TIN matches nothing: clients without one are matched by name only.
    tins = {values['tin'] for _number, values in analysis.rows if values.get('tin')}
    matches = list(
        analysis.kind.model.objects.annotate(name_key=Lower('name')).filter(Q(tin__in=tins) | Q(name_key__in=names))
    )
    analysis.existing = {client.id: client for client in matches}

    # Union-find over rows ('r', number) and existing clients ('c', id).
    parent = {}

    def find(node):
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a, b):
        parent[find(a)] = find(b)

    owners = {}
    for client in matches:
        node = ('c', client.id)
        find(node)
        for key in (('name', _name_key(client.name)), ('tin', client.tin or None)):
            if key[1] is None:
                continue
            if key in owners:
                union(node, owners[key])
            else:
                owners[key] = node
    for number, values in analysis.rows:
        node = ('r', number)
        find(node)
        for key in (('name', _name_key(values['name'])), ('tin', values.get('tin') or None)):
            if key[1] is None:
                continue
            if key in owners:
                union(node, owners[key])
            else:
                owners[key] = node

    components = {}
    for node in list(parent):
        components.setdefault(find(node), []).append(node)

    row_values = dict(analysis.rows)
    for nodes in components.values():
        row_numbers = sorted(n for kind, n in nodes if kind == 'r')
        clients = [analysis.existing[n] for kind, n in nodes if kind == 'c']
        if not row_numbers or (len(row_numbers) == 1 and not clients):
            continue
        if len(clients) > 1:
            listed = ' and '.join(
                f'"{client.name}" (' + (f'TIN {client.tin}' if client.tin else 'no TIN') + ')' for client in clients
            )
            for number in row_numbers:
                analysis.row_errors.append({
                    'row': number, 'field': 'name', 'column': 'Name',
                    'message': f'This row matches more than one existing client by name or TIN: {listed}. '
                               'Correct the name or TIN so it matches only one.',
                })
            continue
        existing = clients[0] if clients else None
        reasons = []
        if existing:
            reasons.append('already exists')
        if len(row_numbers) > 1:
            reasons.append('appears more than once in the file')
        group_id = f'g{row_numbers[0]}'
        analysis.groups.append({
            'id': group_id,
            'reason': 'Same name or TIN: ' + ' and '.join(reasons) + '.',
            'rows': [(number, row_values[number]) for number in row_numbers],
            'existing': existing,
        })
        for number in row_numbers:
            analysis.grouped_rows[number] = group_id
    analysis.groups.sort(key=lambda group: group['rows'][0][0])


def _existing_for_row(analysis, number):
    group_id = analysis.grouped_rows.get(number)
    for group in analysis.groups:
        if group['id'] == group_id:
            return group['existing']
    return None


def _build_notices(analysis):
    notices = analysis.notices
    if analysis.unrecognised:
        notices.append({
            'code': 'unrecognised_columns',
            'message': 'These columns are not recognised and will not be imported: ' + ', '.join(analysis.unrecognised) + '.',
            'columns': analysis.unrecognised,
        })
    kind = analysis.kind
    for field, (_value, label) in kind.defaults.items():
        if field not in analysis.present:
            notices.append({
                'code': f'default_{field}',
                'message': f'There is no {kind.labels[field]} column. New clients will get {label}; '
                           f'clients being updated keep their current {kind.labels[field].lower()}.',
            })
    if not kind.credit:
        return
    if 'available_balance' in analysis.present:
        notices.append({
            'code': 'available_balance_ignored',
            'message': 'The Available Balance column will be ignored. The system calculates it as '
                       'credit limit minus credit utilization.',
        })
    replaced = []
    for number, values in analysis.rows:
        existing = _existing_for_row(analysis, number)
        if existing is None or 'credit_utilization' not in values:
            continue
        if values['credit_utilization'] != existing.credit_utilization:
            replaced.append({
                'row': number, 'name': existing.name, 'currency': str(values.get('currency') or existing.currency),
                'current': _money_text(existing.credit_utilization), 'new': _money_text(values['credit_utilization']),
                'open_requests': existing.service_requests.filter(_still_open()).count(),
            })
    if replaced:
        notices.append({
            'code': 'utilization_replaced',
            'message': f'{len(replaced)} existing client{"s" if len(replaced) != 1 else ""} will have their credit '
                       'utilization replaced by the figure in the file. The current figure already includes every '
                       'request charged to the client, so check the file is not older than those requests.',
            'rows': replaced,
        })
    over = []
    for number, values in analysis.rows:
        existing = _existing_for_row(analysis, number)
        limit = values['credit_limit']
        if 'credit_utilization' in values:
            used = values['credit_utilization']
        else:
            used = existing.credit_utilization if existing else Decimal('0')
        if used > limit:
            currency = values.get('currency') or (existing.currency if existing else DEFAULTS['currency'][0])
            over.append({
                'row': number, 'name': values['name'], 'available_balance': _money_text(limit - used),
                'currency': str(currency),
            })
    if over:
        notices.append({
            'code': 'over_limit',
            'message': f'{len(over)} client{"s" if len(over) != 1 else ""} will start with a negative available '
                       'balance (credit utilization is above the credit limit). Their requests will need approval.',
            'rows': over,
        })


def _still_open():
    from service_requests.models import ServiceRequest

    return ServiceRequest.still_open()


def fingerprint(analysis, clients=None):
    """What the preview showed: the duplicate groups and the existing clients as they were.

    Confirm sends it back, and the import is refused if it no longer matches, so
    nobody imports over changes (a request charged, a client added) they never saw.
    """
    clients = clients if clients is not None else analysis.existing
    shown = {
        'groups': [
            [group['id'], [number for number, _values in group['rows']],
             str(group['existing'].id) if group['existing'] else None]
            for group in analysis.groups
        ],
        'clients': sorted([str(pk), client.updated_at.isoformat()] for pk, client in clients.items()),
    }
    return hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()


# Saving --------------------------------------------------------------------

def changes_between(before, after):
    """{field: [old, new]} for the fields that differ, as text."""
    return {
        field: [str(before[field]), str(after[field])]
        for field in after
        if str(before.get(field)) != str(after[field])
    }


def apply(upload, *, decisions, user, expected_fingerprint=None, kind=None):
    """Save the file with the uploader's decisions ({group id: 'reject' or a row number}).

    Returns the CreditClientImport. Raises ImportNotReady when the file has errors
    or a decision is missing, and ImportFileError when it cannot be read.
    """
    kind = kind or CREDIT
    with transaction.atomic():
        analysis = analyse(upload, kind)
        if analysis.has_errors:
            raise ImportNotReady('The file has errors. Check it again and correct them first.')
        # Hold the matched clients until the import is saved, and make sure they
        # are still as the preview showed them.
        locked = {client.pk: client for client in kind.model.objects.select_for_update().filter(pk__in=list(analysis.existing))}
        if not expected_fingerprint or fingerprint(analysis, locked) != expected_fingerprint:
            raise ImportNotReady(
                'Clients in this file have changed since you checked it (for example a request was charged '
                'or a client was added). Check the file again.'
            )

        chosen = {}  # row number -> existing client or None, for rows to save
        rejected = 0
        for group in analysis.groups:
            decision = decisions.get(group['id'])
            row_numbers = [number for number, _values in group['rows']]
            if decision is None:
                raise ImportNotReady(
                    'Every duplicate needs a decision. The data may have changed since the check; check the file again.'
                )
            if decision == 'reject':
                rejected += len(row_numbers)
                continue
            try:
                keep = int(decision)
            except (TypeError, ValueError):
                keep = None
            if keep not in row_numbers:
                raise ImportNotReady(f'The decision for the duplicate at row {row_numbers[0]} is not one of its rows.')
            chosen[keep] = group['existing']
            rejected += len(row_numbers) - 1

        record = kind.import_model.objects.create(
            uploaded_by=user, file_name=analysis.file_name[:255], rows=len(analysis.rows),
        )
        created = updated = 0
        try:
            for number, values in analysis.rows:
                if number in analysis.grouped_rows and number not in chosen:
                    continue
                existing = chosen.get(number)
                if existing is None:
                    data = {field: default for field, (default, _label) in kind.defaults.items()}
                    data.update(values)
                    client = kind.model.objects.create(**data, created_by=user, updated_by=user)
                    kind.change_model.objects.create(
                        client=client, changed_by=user, source=CreditClientChange.Source.IMPORTED,
                        client_import=record, changes={},
                    )
                    created += 1
                    continue
                client = locked[existing.pk]
                if kind.credit and 'currency' in values and values['currency'] != client.currency:
                    problem = client.currency_change_problem(sets_utilization='credit_utilization' in values)
                    if problem:
                        raise ImportNotReady(f'Row {number}: "{client.name}" is {client.currency}. {problem}')
                before = client_values(client)
                for field, value in values.items():
                    setattr(client, field, value)
                client.updated_by = user
                client.save()
                changes = changes_between(before, client_values(client))
                if changes:
                    kind.change_model.objects.create(
                        client=client, changed_by=user, source=CreditClientChange.Source.IMPORTED,
                        client_import=record, changes=changes,
                    )
                updated += 1
        except IntegrityError:
            raise ImportNotReady('Clients changed while this file was being imported. Check the file again.')

        record.created_count, record.updated_count, record.rejected_count = created, updated, rejected
        record.save(update_fields=['created_count', 'updated_count', 'rejected_count'])
        return record


def template_workbook(kind=None):
    """An .xlsx with the expected headers, TIN and Phone formatted as text."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    kind = kind or CREDIT
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = kind.title
    sheet.append([header for _field, header, _required in kind.columns])
    for index, (field, header, required) in enumerate(kind.columns, start=1):
        cell = sheet.cell(row=1, column=index)
        cell.font = Font(bold=True)
        letter = cell.column_letter
        sheet.column_dimensions[letter].width = max(14, len(header) + 4)
        if field in ('tin', 'phone'):
            for row in range(2, 1002):
                sheet.cell(row=row, column=index).number_format = '@'
    notes = workbook.create_sheet('How to fill')
    notes.append(['Column', 'Required', 'Rules'])
    rules = kind.rules
    for field, header, required in kind.columns:
        notes.append([header, 'Yes' if required else 'No', rules[field]])
    if kind.credit:
        notes.append([])
        notes.append(['Available balance is not imported: it is always credit limit minus credit utilization.'])
    for letter, width in (('A', 22), ('B', 10), ('C', 80)):
        notes.column_dimensions[letter].width = width
    output = io.BytesIO()
    workbook.save(output)
    return output.getvalue()
