"""Derived, read-only tenant (forwarder) view for the super admin.

There is no tenant table yet. A tenant is a forwarder such as FTL, worked out from the
branch names, which already begin with the forwarder's name ("FTL ANTWERP", "FTL RTM",
"F.T.L. FRANCE"). From there:

  branch        -> tenant        : the forwarder prefix on the branch name/call name
  account       -> tenant        : the tenant of the branches it shares a user with
  user          -> tenant        : the tenant of the user's branches, else of the user's accounts

Nothing here writes to the database. When tenants become real records, replace the
derivation in _tenant_key and build_tenants with table lookups; the route and templates
can stay.
"""
import re

from app.models.models import Branch, Tenant, User, UserAccountMapping, UserBranchMapping

UNASSIGNED = '_unassigned'


def _stored_tenants():
    """Tenant rows keyed by derived key. Empty (not an error) if the table isn't there yet."""
    try:
        rows = Tenant.query.all()
    except Exception:
        return {}
    out = {}
    for r in rows:
        key = _tenant_key(r.name) or (r.name or '').upper()
        out[key] = r
    return out


def _tenant_key(text):
    """The forwarder key from a branch name or call name: the first word, dots removed,
    upper-cased. 'FTL ANTWERP' -> 'FTL'; 'F.T.L. FRANCE' -> 'FTL'; 'FTL RTM' -> 'FTL'."""
    if not text:
        return None
    cleaned = text.replace('.', ' ')
    parts = [p for p in re.split(r'\s+', cleaned.strip()) if p]
    return parts[0].upper() if parts else None


def _branch_tenant(branch):
    return _tenant_key(branch.call_name) or _tenant_key(branch.name)


def _display_name(key, branches):
    """A readable tenant name: the key, unless every branch shares a longer common first
    word we can show instead. Keeps 'FTL' as 'FTL'."""
    return key


def build_tenants():
    """All tenants with their branches, accounts, users and counts, plus any unassigned
    users under a final bucket. Sorted by name, the unassigned bucket last."""
    branches = Branch.query.all()
    branch_tenant = {b.id: (_branch_tenant(b) or UNASSIGNED) for b in branches}

    # branch_id (str) -> set of user_ids, and user_id -> set of account_ids
    user_branches = {}
    for m in UserBranchMapping.query.all():
        user_branches.setdefault(m.user_id, set()).add(str(m.branch_id))
    user_accounts = {}
    for m in UserAccountMapping.query.all():
        user_accounts.setdefault(m.user_id, set()).add(m.account_id)

    # account_id -> tenant, from users who carry both a branch and that account
    account_tenant = {}
    for uid, accts in user_accounts.items():
        for bid in user_branches.get(uid, ()):
            t = branch_tenant.get(bid)
            if t and t != UNASSIGNED:
                for acc in accts:
                    account_tenant.setdefault(acc, t)

    tenants = {}

    def bucket(key):
        return tenants.setdefault(key, {'key': key, 'branches': [], 'account_ids': set(), 'users': [], 'row': None})

    # Stored tenant rows first, so an added tenant with no branches still appears.
    stored = _stored_tenants()
    for key, row in stored.items():
        bucket(key)['row'] = row

    for b in branches:
        bucket(branch_tenant[b.id])['branches'].append(b)

    users = User.query.filter(User.role.in_(['customer', 'customer_admin'])).all()
    for u in users:
        keys = {branch_tenant.get(bid) for bid in user_branches.get(u.id, ())}
        keys.discard(None); keys.discard(UNASSIGNED)
        if not keys:
            keys = {account_tenant.get(acc) for acc in user_accounts.get(u.id, ())}
            keys.discard(None)
        for acc in user_accounts.get(u.id, ()):  # make sure the account shows under its tenant
            t = account_tenant.get(acc)
            if t:
                bucket(t)['account_ids'].add(acc)
        if not keys:
            bucket(UNASSIGNED)['users'].append(u)
            continue
        for key in keys:
            bucket(key)['users'].append(u)

    result = []
    for key, data in tenants.items():
        row = data['row']
        if key == UNASSIGNED:
            name = 'Unassigned'
        elif row is not None:
            name = row.name
        else:
            name = _display_name(key, data['branches'])
        result.append({
            'key': key,
            'name': name,
            'is_unassigned': key == UNASSIGNED,
            'stored': row is not None,
            'row': row,
            'branches': sorted(data['branches'], key=lambda b: b.name or ''),
            'account_ids': sorted(data['account_ids']),
            'users': sorted(data['users'], key=lambda u: (u.role != 'customer_admin', u.name or '')),
            'branch_count': len(data['branches']),
            'account_count': len(data['account_ids']),
            'user_count': len(data['users']),
        })
    result.sort(key=lambda t: (t['is_unassigned'], t['name'].lower()))
    return result


def get_tenant(key):
    """One tenant by key, or None."""
    key = (key or '').upper() if key != UNASSIGNED else key
    for t in build_tenants():
        if t['key'] == key:
            return t
    return None
