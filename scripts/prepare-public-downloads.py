#!/usr/bin/env python3
"""Stage the public Pages download site from exact released commits and assets.
The source repository may be private. No working tree, credentials or branch
history are exported; git archive is always run for an allowlisted release tag.
"""
import argparse
import hashlib
import html
import json
import pathlib
import re
import shutil
import subprocess
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO = 'gala0x/maru'
REPO_ID = 1350258370
OWNER_ID = 30874450
HOST = 'https://getmaru.app'
TAG = re.compile(r'v(\d+\.\d+\.\d+)\Z')
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]*\Z')
SHA = re.compile(r'[a-f0-9]{64}\Z')

def run(*args):
    return subprocess.check_output(args, cwd=ROOT)

def require(condition, message):
    if not condition:
        raise RuntimeError(message)

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()

def page(title, body):
    return ('<!doctype html>\n<html lang="en"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{html.escape(title)} · Maru</title>'
            '<style>body{max-width:48rem;margin:4rem auto;padding:0 1.5rem;font:17px/1.6 system-ui;color:#171717;background:#fff}a{color:inherit}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.6 monospace}h1{line-height:1.1}ul{padding-left:1.25rem}</style>'
            f'<main><p><a href="/">Maru Mail</a></p><h1>{html.escape(title)}</h1>{body}</main></html>\n')

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--config', type=pathlib.Path, default=ROOT/'site-downloads.json')
    p.add_argument('--output', type=pathlib.Path, required=True)
    p.add_argument('--assets-root', type=pathlib.Path, help='Already downloaded fixtures; still verify every hash')
    args = p.parse_args()
    cfg = json.loads(args.config.read_text())
    require(cfg['repository'] == REPO, 'Wrong repository')
    if not args.assets_root:
        meta = json.loads(run('gh','api',f'repos/{REPO}'))
        require(meta['id'] == REPO_ID and meta['owner']['id'] == OWNER_ID and meta['full_name'].lower() == REPO, 'Wrong GitHub identity')
    out = args.output.resolve()
    require(not out.exists(), 'Output must be a new directory')
    shutil.copytree(ROOT/'site', out)
    version = cfg['current']
    require(TAG.fullmatch('v'+version), 'Invalid current version')
    index = out/'index.html'
    index.write_text(index.read_text().replace('__MARU_CURRENT__',version))
    releases = cfg['releases']; require(version in releases, 'Current release absent')
    docs = out/'docs'; docs.mkdir(); updates = out/'updates'; updates.mkdir()
    download_root = out/'downloads'; download_root.mkdir()
    rows = []
    for rel, record in sorted(releases.items(), reverse=True):
        require(TAG.fullmatch('v'+rel), 'Bad version')
        tag = 'v'+rel
        commit = run('git','rev-parse',tag+'^{commit}').decode().strip()
        require(commit == record['commit'], f'{tag}: commit changed')
        dest = download_root/rel; dest.mkdir()
        names = record['assets']; require(names and all(NAME.fullmatch(n) and SHA.fullmatch(v) for n,v in names.items()), 'Invalid assets')
        if args.assets_root:
            for name in names: shutil.copyfile(args.assets_root/rel/name, dest/name)
        else:
            cmd=['gh','release','download',tag,'--repo',REPO,'--dir',str(dest)]
            for name in names:cmd += ['--pattern',name]
            run(*cmd)
        for name, expected in names.items(): require(digest(dest/name) == expected, f'{tag}: hash mismatch: {name}')
        # The full corresponding source of the exact released tag, not main.
        source = dest/f'Maru-{rel}-source.tar.gz'
        subprocess.run(['git','archive','--format=tar.gz',f'--prefix=maru-{rel}/','--output='+str(source),commit],cwd=ROOT,check=True)
        require(source.stat().st_size > 0, 'Empty source archive')
        lines=[f'{digest(dest/name)}  {name}\n' for name in sorted(names)]
        lines.append(f'{digest(source)}  {source.name}\n')
        (dest/'PUBLIC-SHA256SUMS.txt').write_text(''.join(lines))
        file_links = ''.join(f'<li><a href="/downloads/{rel}/{html.escape(n)}">{html.escape(n)}</a></li>' for n in sorted(names) if n.endswith(('.dmg','.exe','.msi')))
        rows.append(f'<h2>Maru {rel}</h2><p>Release source commit: <code>{commit}</code></p><ul>{file_links}<li><a href="/downloads/{rel}/{source.name}">Corresponding source (AGPL-3.0)</a></li><li><a href="/downloads/{rel}/PUBLIC-SHA256SUMS.txt">SHA-256 checksums</a></li></ul>')
        if rel == version:
            meta = json.loads((dest/'latest.json').read_text()); require(meta['version']==rel, 'Wrong update version')
            for plat, entry in meta['platforms'].items():
                url=urllib.parse.urlsplit(entry['url']); name=urllib.parse.unquote(url.path.split('/')[-1]); require(name in names and name+'.sig' in names, 'Missing signed update artifact')
                require(entry['signature'].strip()==(dest/(name+'.sig')).read_text().strip(), 'Signature metadata mismatch')
                entry['url']=f'{HOST}/downloads/{rel}/{name}'
            require(bool(meta['platforms']), 'No updater platform')
            (updates/'latest.json').write_text(json.dumps(meta,indent=2)+'\n')
            for filename,slug,title in [('docs/CONNECT-AN-AGENT.md','connect-an-agent','Connect an agent'),('docs/PERMISSION-MODEL.md','permission-model','Permission model'),('SECURITY.md','security','Security policy')]:
                raw=run('git','show',f'{commit}:{filename}').decode(); (docs/(slug+'.md')).write_text(raw); (docs/(slug+'.html')).write_text(page(title,f'<p><a href="{slug}.md">Download the original Markdown</a></p><pre>{html.escape(raw)}</pre>'))
    (download_root/'index.html').write_text(page('Downloads and source','<p>Apple Silicon Mac builds and the Windows preview. Corresponding source is available for each listed release under AGPL-3.0. Verify any downloaded file using its checksums.</p>'+''.join(rows)))
    require((download_root/version/f'Maru_{version}_aarch64.dmg').exists(),'Missing current Macintosh installer')
    # Verify generated count and every local target used by the new updater.
    for entry in json.loads((updates/'latest.json').read_text())['platforms'].values():
        u=urllib.parse.urlsplit(entry['url']); require(u.scheme=='https' and u.netloc=='getmaru.app' and (out/u.path.lstrip('/')).is_file(),'Broken public update URL')
    print(f'Prepared {len(releases)} exact released source archives and {sum(len(r["assets"]) for r in releases.values())} verified assets; current {version}')

if __name__ == '__main__': main()
