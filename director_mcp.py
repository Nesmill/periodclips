"""MCP endpoint (streamable HTTP, JSON replies) so any agent harness can work in Producciones.

Connect with the URL http://127.0.0.1:8765/mcp. No extra dependency: the protocol
part needed here is JSON-RPC 2.0 with initialize, ping, tools/list and tools/call.
"""
import json, logging, time

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

import atelier

VERSIONS = ('2025-06-18', '2025-03-26', '2024-11-05')
s = D = None

GUIDE = '''You are working in PeriodClips Producciones, a visual production desk. The person watches every step live and can stop, edit or redirect you.

Stages, in order: idea, guion (script), mundo (characters, locations, props), storyboard (one frame per shot), tomas (one video per shot), montaje (cut).
Work like this:
1. get_project. Read the brief, the style, "stops" and the latest messages. Everything the person wrote or edited wins over your version.
2. Before each block of work call set_status with one short plain sentence, so the person sees what you are doing now.
3. Write items in small batches with write_items as you go, not all at the end. Kinds: brief, scene, character, location, prop, shot, audio.
   shot fields: title, text (what happens), camera, duration (seconds), dialogue, speaker, prompt (still frame), motion (what moves), refs (ids of the characters and places in it).
   scene fields: title, text, place, time, dialogue, sources. audio fields: title, text, role ("music" or "voice").
4. Media: if you can create images, video or audio yourself, save the file and use attach_media with its absolute path. Otherwise request_render with a Higgsfield model.
   request_render only prices the job. It starts when the person approves it or when it fits in the credit budget they set. Never ask for a cheaper trick around that.
5. At the end of a stage call request_review, then wait_for_user. A stage listed in "stops" blocks all later stages until it is approved.
6. When wait_for_user returns changes or a message, act on it, and say what you changed with set_status. If it times out, call it again; stop waiting after about 10 minutes and tell the person where things stand.
7. assemble makes a watchable cut at any time: shots without video use their frame, shots without a frame use a text slate. Do it early to judge pacing before paying for video.
Write item text in the person's language. Keep names, clothes, light and style wording identical across prompts, and pass the approved character image as a reference in every shot that shows the character.
Never invent facts, prices, reviews or sources. Do not use real people's likeness or existing characters unless the person says they have the rights.'''

STR = {'type': 'string'}
PID = {'project_id': STR}


def tool(name, text, props=None, required=(), read=False):
    return {'name': name, 'description': text, 'inputSchema': {'type': 'object', 'properties': props or {}, 'required': list(required)},
            'annotations': {'readOnlyHint': read, 'destructiveHint': name == 'delete_item'}}


TOOLS = [
    tool('studio_guide', 'How to work in this studio, plus the guide for each format. Call this first.', read=True),
    tool('list_projects', 'Productions with their stage and progress.', read=True),
    tool('create_project', 'Create a production. Only when the person asked for a new one.',
         {'title': STR, 'format': {'type': 'string', 'enum': ['corto', 'anime', 'anuncio', 'historia', 'explicador', 'libre']},
          'aspect': {'type': 'string', 'enum': ['16:9', '9:16', '1:1', '4:5', '21:9']}, 'style': {'type': 'string', 'description': 'Look, written once and reused in every prompt'},
          'brief': {'type': 'object', 'description': 'Question -> answer', 'additionalProperties': STR}}, ['title', 'format']),
    tool('get_project', 'Full state: brief, items with ids, takes with local file paths, stage states, stops, budget and recent messages.', PID, ['project_id'], True),
    tool('set_status', 'Show the person what you are doing right now, in one short sentence.', {**PID, 'text': STR}, ['project_id', 'text']),
    tool('write_items', 'Create items, or update them when "id" is given (only the fields you send change).',
         {**PID, 'items': {'type': 'array', 'items': {'type': 'object', 'properties': {
             'id': STR, 'kind': {'type': 'string', 'enum': ['brief', 'scene', 'character', 'location', 'prop', 'shot', 'audio']}, 'pos': {'type': 'number'}, 'title': STR, 'text': STR,
             'place': STR, 'time': STR, 'dialogue': STR, 'speaker': STR, 'voice': STR, 'prompt': STR, 'motion': STR, 'camera': STR, 'duration': {'type': 'number'},
             'role': {'type': 'string', 'enum': ['music', 'voice']}, 'refs': {'type': 'array', 'items': STR}, 'sources': {'type': 'array', 'items': STR}}}}}, ['project_id', 'items']),
    tool('delete_item', 'Remove one item and its takes.', {'item_id': STR}, ['item_id']),
    tool('attach_media', 'Attach a local image, video or audio file you made to an item as a new take.', {'item_id': STR, 'path': {'type': 'string', 'description': 'Absolute path on this computer'}, 'note': STR}, ['item_id', 'path']),
    tool('list_models', 'Higgsfield models of one type, or the options of one model.', {'type': {'type': 'string', 'enum': ['image', 'video', 'audio']}, 'model': STR}, read=True),
    tool('request_render', 'Price a Higgsfield render for an item. Starts only by the person\'s approval or inside their budget.',
         {'item_id': STR, 'model': STR, 'prompt': STR, 'params': {'type': 'object'},
          'refs': {'type': 'array', 'items': {'type': 'object', 'properties': {'take': STR, 'role': {'type': 'string', 'description': 'image_references, video_references, start_image or end_image'}}, 'required': ['take']}}},
         ['item_id', 'model', 'prompt']),
    tool('request_review', 'Say a stage is ready for the person to look at.', {**PID, 'stage': {'type': 'string', 'enum': ['idea', 'guion', 'mundo', 'storyboard', 'tomas', 'montaje']}, 'note': STR}, ['project_id', 'stage']),
    tool('wait_for_user', 'Wait up to 50 s for something new from the person or a finished render. Pass the "cursor" from the last call.',
         {**PID, 'cursor': {'type': 'integer'}, 'seconds': {'type': 'integer', 'minimum': 1, 'maximum': 50}}, ['project_id'], True),
    tool('assemble', 'Cut all shots in order into one video. Free and local.', {**PID, 'captions': {'type': 'boolean'}}, ['project_id']),
]


def brief_view(pid):
    p = D.view(pid); home = D.folder(pid)
    items = []
    for i in p['items']:
        takes = [{'take': t['id'], 'kind': t['kind'], 'state': t['state'], 'chosen': bool(t['chosen']), 'credits': t['credits'], 'note': t['note'],
                  'path': str(home / t['file']) if t['file'] else None} for t in i['takes'][:6]]
        items.append({'id': i['id'], 'kind': i['kind'], 'pos': i['pos'], **i['data'], 'review': i['states'], 'last_edit_by': i['by'], 'takes': takes})
    return {'id': pid, 'title': p['title'], 'format': p['format'], 'format_guide': D.FORMATS[p['format']]['guide'], 'aspect': p['aspect'], 'style': p['style'],
            'current_stage': p['stage'], 'stages': p['stages'], 'stops': [k for k, v in p['gates'].items() if v], 'paused': bool(p['paused']),
            'budget_left': max(0, p['budget'] - p['spent']), 'items': items, 'cursor': p['rev'],
            'recent': [{'who': f['who'], 'what': f['kind'], 'text': f['text'], 'item': f['item']} for f in p['feed'][-20:]]}


def wait(pid, cursor=None, seconds=45):
    p = D.project(pid); cursor = D.rev(pid) if cursor is None else int(cursor); end = time.time() + min(50, max(1, int(seconds)))
    while True:
        with s.db() as c:
            rows = [dict(r) for r in c.execute("SELECT id,who,kind,text,item FROM pd_feed WHERE pid=? AND id>? AND who IN ('user','app') ORDER BY id LIMIT 60", (pid, cursor))]
        if rows or time.time() >= end or s.closing.is_set():
            p = D.project(pid)
            return {'news': rows, 'cursor': rows[-1]['id'] if rows else cursor, 'timed_out': not rows, 'stages': p['stages'], 'paused': bool(p['paused']), 'budget_left': max(0, p['budget'] - p['spent'])}
        with D.wake: D.wake.wait(min(2, max(.05, end - time.time())))


def call(name, a, agent):
    pid = a.get('project_id')
    if not pid and a.get('item_id'): pid = D.item(a['item_id'])['pid']
    if pid:
        D.project(pid)
        with s.db() as c: c.execute('UPDATE pd_projects SET agent=?,agent_seen=? WHERE id=?', (agent, time.time(), pid))
    if name == 'studio_guide': return {'guide': GUIDE, 'formats': {k: v['guide'] for k, v in D.FORMATS.items()}}
    if name == 'list_projects':
        return [{'id': p['id'], 'title': p['title'], 'format': p['format'], 'stage': p['stage'], 'shots': p['shots'], 'seconds': p['seconds'], 'paused': bool(p['paused'])} for p in D.listing()]
    if name == 'create_project': return brief_view(D.create(a.get('title'), a.get('format', 'libre'), a.get('aspect'), a.get('brief'), a.get('style', ''), 'agent', agent))
    if name == 'get_project': return brief_view(pid)
    if name == 'set_status':
        text = D.clean(a.get('text'), 200)
        with s.db() as c: c.execute('UPDATE pd_projects SET doing=? WHERE id=?', (text, pid))
        D.feed(pid, 'agent', 'estado', text); return {'ok': True, 'paused': bool(D.project(pid)['paused'])}
    if name == 'write_items': return {'ids': D.write(pid, a.get('items'), 'agent')}
    if name == 'delete_item': D.remove(a['item_id'], 'agent'); return {'ok': True}
    if name == 'attach_media': return {'take': D.attach(a['item_id'], a['path'], a.get('note', ''), 'agent')}
    if name == 'list_models':
        return atelier.models(a['model']) if a.get('model') else [{'model': m['job_type'], 'name': m['display_name']} for m in atelier.catalog_all() if m['type'] == a.get('type', 'video')]
    if name == 'request_render': return D.quote(a['item_id'], a['model'], a['prompt'], a.get('params'), a.get('refs'), 'agent')
    if name == 'request_review': D.request_review(pid, a.get('stage'), a.get('note', '')); return {'ok': True, 'next': 'wait_for_user', 'cursor': D.rev(pid)}
    if name == 'wait_for_user': return wait(pid, a.get('cursor'), a.get('seconds', 45))
    if name == 'assemble': return {'take': D.assemble(pid, a.get('captions') is not False, 'agent'), 'next': 'wait_for_user reports when it is ready'}
    raise HTTPException(404, 'Unknown tool: ' + str(name))


def answer(msg, agent):
    mid, method, params = msg.get('id'), msg.get('method'), msg.get('params') or {}
    ok = lambda r: {'jsonrpc': '2.0', 'id': mid, 'result': r}
    if method == 'initialize':
        v = params.get('protocolVersion')
        return ok({'protocolVersion': v if v in VERSIONS else VERSIONS[0], 'capabilities': {'tools': {'listChanged': False}},
                   'serverInfo': {'name': 'periodclips', 'title': 'PeriodClips Producciones', 'version': '1.0.0'}, 'instructions': GUIDE})
    if method == 'ping': return ok({})
    if method == 'tools/list': return ok({'tools': TOOLS})
    if method == 'tools/call':
        try: body, bad = call(params.get('name'), params.get('arguments') or {}, agent), False
        except HTTPException as e: body, bad = {'error': e.detail}, True
        except (KeyError, TypeError, ValueError) as e: body, bad = {'error': f'Missing or invalid argument: {e}'}, True
        except Exception as e: logging.exception('mcp %s', params.get('name')); body, bad = {'error': str(e)[:300]}, True
        return ok({'content': [{'type': 'text', 'text': json.dumps(body, ensure_ascii=False)}], 'isError': bad})
    return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': -32601, 'message': f'Method not found: {method}'}}


KNOWN = (('hermes', 'Hermes'), ('claude', 'Claude Code'), ('codex', 'Codex'), ('cursor', 'Cursor'), ('gemini', 'Gemini'))


def agent_name(request):
    ua = (request.headers.get('user-agent') or '').lower()
    return next((n for k, n in KNOWN if k in ua), 'Agente')


def setup(studio):
    global s, D
    import director
    s, D = studio, director; names = {}

    @s.app.post('/mcp')
    async def mcp(request: Request):
        # A page on another domain can point its own name at 127.0.0.1; refuse any other Host.
        if (request.headers.get('host') or '').rsplit(':', 1)[0] not in ('127.0.0.1', 'localhost'): return JSONResponse({'detail': 'Host no permitido'}, 403)
        try: msg = json.loads(await request.body())
        except ValueError: return JSONResponse({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32700, 'message': 'Parse error'}}, 400)
        batch = msg if isinstance(msg, list) else [msg]
        if not batch or len(batch) > 20 or not all(isinstance(m, dict) for m in batch): return JSONResponse({'jsonrpc': '2.0', 'id': None, 'error': {'code': -32600, 'message': 'Invalid request'}}, 400)
        sid = request.headers.get('mcp-session-id') or D.ident(); out = []
        for m in batch:
            if m.get('method') == 'initialize':
                given = ((m.get('params') or {}).get('clientInfo') or {})
                if len(names) > 200: names.clear()
                label = D.clean(given.get('title') or given.get('name'), 40)
                names[sid] = next((n for k, n in KNOWN if k in label.lower()), label if label.lower() not in ('', 'mcp') else agent_name(request))
            if 'id' in m and 'method' in m: out.append(await run_in_threadpool(answer, m, names.get(sid) or agent_name(request)))
        head = {'Mcp-Session-Id': sid}
        if not out: return Response(status_code=202, headers=head)
        return JSONResponse(out if isinstance(msg, list) else out[0], headers=head)

    @s.app.get('/mcp')
    def no_stream(): return Response(status_code=405, headers={'Allow': 'POST'})
