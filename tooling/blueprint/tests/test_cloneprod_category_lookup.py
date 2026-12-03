import json
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest


ARCHIVE = Path(__file__).parents[1] / 'prereqs/CloneProd.tgz'
VARIABLES = ['categoryName', 'categoryFloatingIPName', 'categoryValue']


def script(variable):
    member = f'CloneProd/scripts/Profile_Default_variable_{variable}_Task_SampleTask.py'
    with tarfile.open(ARCHIVE) as archive:
        return archive.extractfile(member).read().decode().replace(
            '@@{categoryName}@@', 'Environment')


@pytest.mark.parametrize('variable', VARIABLES)
def test_lookup_collects_every_page_in_stable_order(variable, capsys):
    # More than two pages, including multiple values for the same key.
    rows = [dict(extId=str(i), key='Environment', value=f'Value{i:03}')
            for i in range(120)]
    rows += [dict(extId='production', key='Environment', value='Production'),
             dict(extId='other', key='Other', value='Production')]
    pages = []

    def urlreq(url, **kwargs):
        parsed = urlsplit(url)
        assert parsed.path == '/api/prism/v4.0/config/categories'
        query = parse_qs(parsed.query)
        assert query['$orderby'] == ['key,value']
        assert set(query['$select'][0].split(',')) == {'extId', 'key', 'value'}
        page = int(query['$page'][0])
        limit = int(query['$limit'][0])
        assert 1 <= limit <= 100
        pages.append(page)
        selected = rows
        if variable == 'categoryValue':
            assert query['$filter'] == ["key eq 'Environment'"]
            selected = [r for r in rows if r['key'] == 'Environment']
        else:
            assert '$filter' not in query
        selected = sorted(selected, key=lambda r: (r['key'], r['value']))
        return SimpleNamespace(ok=True, content=json.dumps({
            'data': selected[page * limit:(page + 1) * limit],
            'metadata': {'totalAvailableResults': len(selected)},
        }))

    exec(script(variable), {'json': json, 'urlreq': urlreq})
    actual = capsys.readouterr().out.strip().split(',')
    expected = (sorted({r['value'] for r in rows if r['key'] == 'Environment'})
                if variable == 'categoryValue' else ['Environment', 'Other'])
    assert actual == expected
    assert len(pages) >= 3
    assert pages == list(range(len(pages)))


@pytest.mark.parametrize('variable', VARIABLES)
def test_lookup_does_not_return_partial_options_after_api_failure(variable, capsys):
    calls = []

    def urlreq(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return SimpleNamespace(ok=True, content=json.dumps({
                'data': [{'key': 'Environment', 'value': 'Production'}],
            }))
        return SimpleNamespace(ok=False, status_code=503, content='unavailable')

    with pytest.raises(SystemExit):
        exec(script(variable), {'json': json, 'urlreq': urlreq,
                                'exit': sys.exit})
    output = capsys.readouterr().out
    assert '503' in output
    assert 'Production' not in output
