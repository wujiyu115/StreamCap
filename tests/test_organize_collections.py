import json
from contextlib import closing

from app.core.collection_downloads import CollectionDownloads
from scripts import organize_collections as migration


def test_organize_verified_only_skips_conflicts_and_is_repeatable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    manager = CollectionDownloads(tmp_path)
    root = '115:备份/收藏'
    migration.CONFIG.write_text('[115]\ntype = webdav\nurl = https://example.com/dav\nsc_collection_dir = 备份/收藏\n')
    remote = {}
    with closing(manager.ledger.connect()) as db, db:
        for ident in ('101', '102', '103', '104'):
            name = f'{ident}.mp4'
            remote[f'{root}/{ident}'] = [{'Name': name, 'Size': 10, 'IsDir': False}]
            db.execute('INSERT INTO history VALUES (?,?,?,?,?,?)', (ident, '', 'A/B', 'video', 1, 123))
            db.execute('INSERT INTO collection_uploads VALUES (?,?,?,?,?)',
                       (ident, 'old', json.dumps([[name, 10, 'hash']]), 1, ident != '104'))
    remote[f'{root}/A_B/102'] = []
    remote[f'{root}/103'].append({'Name': 'notes', 'IsDir': True})
    moves = []

    def fake(command, *args, allow_missing=False):
        if command == 'moveto':
            src, dst, flag = args
            assert flag == '--ignore-existing'
            assert dst not in remote
            remote[dst] = remote.pop(src)
            moves.append((src, dst))
        elif args[0] == root:
            entries = [key.removeprefix(root + '/').split('/')[0] for key in remote]
            return json.dumps([{'Name': name} for name in sorted(set(entries))])
        elif allow_missing and args[-1] not in remote:
            return None
        else:
            return json.dumps(remote[args[-1]])
        return None

    monkeypatch.setattr(migration, 'rclone', fake)
    migration.organize()
    assert not moves
    migration.organize(apply=True)
    migration.organize(apply=True)
    assert moves == [(f'{root}/101', f'{root}/A_B/101')]
    assert all(f'{root}/{ident}' in remote for ident in ('102', '103', '104'))
    assert manager.ledger.history(0, 10)['total'] == 4
