"""Isolated UI fixture for the ClipStudio Dashboard redesign (port 8766).

Builds a throwaway CLIP_DATA with two simulated live recordings (real archived
footage looped through FFmpeg into a sliding fMP4 HLS window, like a capture),
vertical clips with varied labels, review leads and batches. Nothing here
touches the real library. Usage: python qa_dashboard_fixture.py <empty dir>
"""
import os, sys, time, json, shutil, subprocess, pathlib, atexit
os.environ['CLIP_DATA'] = sys.argv[1]
import studio, uvicorn

REAL = pathlib.Path(__file__).resolve().parent / 'data' / 'batches'
KAI = REAL / 'f60b613231d04bb0a629a8988996a8f1'
RUB = REAL / '52651c0b34c249358523551319c22177'
NO_WINDOW = 0x08000000
now = time.time()
procs = []
atexit.register(lambda: [p.kill() for p in procs])


def run(args):
    subprocess.run(args, check=True, capture_output=True, creationflags=NO_WINDOW)


live = [('a' * 32, 'https://www.youtube.com/watch?v=LHoHInbPkk0', 'PLAYING GTA 6 FOR THE FIRST TIME (DAY 3)', 'Kai Cenat Live', 'en', KAI / 'a000_000012.ts', 2400),
        ('b' * 32, 'https://www.twitch.tv/rubius', 'Rubius (live)', 'Rubius', 'es', RUB / 'a000_000004.ts', 860)]
with studio.db() as c:
    for sid, url, title, channel, lang, _, age in live:
        c.execute('INSERT INTO sessions(id,url,created,status,note,language,attempt,reconnects) VALUES(?,?,?,?,?,?,?,?)', (sid, url, now - age, 'recording', 'fixture', lang, 0, 1 if sid[0] == 'b' else 0))
        c.execute('INSERT INTO sources VALUES(?,?,?,?,?)', (sid, title, channel, None, now))
        for seq in range(int(age // 60)):
            c.execute("INSERT INTO chunks(session_id,name,attempt,seq,status,duration) VALUES(?,?,?,?,'deleted',60)", (sid, f'a000_{seq:06d}.ts', 0, seq))
    c.execute("INSERT INTO chunks(session_id,name,attempt,seq,status,duration) VALUES(?,?,?,?,'pending',60)", ('a' * 32, 'a000_000099.ts', 0, 99))

for sid, *_, source, _ in live:
    folder = studio.DATA / 'live' / sid; folder.mkdir(parents=True, exist_ok=True)
    procs.append(subprocess.Popen(['ffmpeg', '-v', 'error', '-re', '-stream_loop', '-1', '-i', str(source), '-map', '0:v:0', '-map', '0:a:0',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '60', '-sc_threshold', '0', '-vf', 'scale=-2:540', '-c:a', 'aac',
        '-f', 'hls', '-hls_time', '2', '-hls_list_size', '600', '-hls_flags', 'delete_segments+omit_endlist+independent_segments+temp_file',
        '-hls_segment_type', 'fmp4', '-hls_fmp4_init_filename', 'init.mp4', '-hls_segment_filename', 'preview_000_%06d.m4s', 'live.m3u8'],
        cwd=folder, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW))

# batches: one collecting per live, one ready
with studio.db() as c:
    c.execute("INSERT INTO batches(id,session_id,created,status,target_seconds,seconds) VALUES(?,?,?,?,?,?)", ('c' * 32, 'a' * 32, now - 2300, 'collecting', 3600, 2280))
    c.execute("INSERT INTO batches(id,session_id,created,status,target_seconds,seconds,note) VALUES(?,?,?,?,?,?,?)", ('d' * 32, 'b' * 32, now - 9000, 'ready', 3600, 3604, ''))
for bid in ('c' * 32, 'd' * 32): (studio.BATCH_ROOT / bid).mkdir(parents=True, exist_ok=True)

# clips: real footage rendered vertical, varied editorial metadata
specs = [
    (KAI / 'a000_000012.ts', 40, 43, 'a' * 32, dict(batch_draft=dict(batch_id='x', start=0, end=43, framing=[0.5, 'wide']), manual_edit=dict(title='24 hours awake — Kai finally goes to sleep'), captions_source='editor', subtitles=True), None, 1, 1, 3600),
    (RUB / 'a000_000004.ts', 5, 31, 'b' * 32, dict(editorial_selection=dict(clips=[dict(trigger_type='Reacción / Risa', on_screen_title_hook='No se esperaba ese final')]), subtitles=True), 'risa', 0, 0, 900),
    (KAI / 'a000_000005.ts', 10, 28, 'a' * 32, dict(manual_edit=dict(review_id='r', kind='manual', title='Chat decides if he sleeps'), subtitles=True), None, 0, 1, 1700),
    (RUB / 'a000_000007.ts', 0, 24, 'b' * 32, dict(editorial_selection=dict(clips=[dict(trigger_type='Pregunta / Respuesta', on_screen_title_hook='¿Quién ganó la apuesta?')]), subtitles=True), 'pregunta', None, 0, 300),
    (KAI / 'a000_000002.ts', 20, 52, 'a' * 32, dict(subtitles=False), 'calma', None, 0, 120),
    (RUB / 'a000_000010.ts', 12, 30, 'b' * 32, dict(manual_edit=dict(review_id='r', kind='visual', title='El momento del gol'), subtitles=True), None, 1, 0, 60),
]
for i, (src, a, b, sid, sidecar, beat, kept, watch, age) in enumerate(specs):
    cid = f'{i:x}' * 32
    dest = studio.DATA / 'auto_clips' / f'{cid}.mp4'
    run(['ffmpeg', '-v', 'error', '-y', '-ss', str(a), '-i', str(src), '-t', str(b - a), '-filter_complex',
         '[0:v]split[b][f];[b]scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,gblur=sigma=26,eq=brightness=-0.1[bb];[f]scale=720:-2[ff];[bb][ff]overlay=0:(H-h)/2',
         '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '26', '-c:a', 'aac', '-movflags', '+faststart', str(dest)])
    dest.with_suffix('.json').write_text(json.dumps(dict(sidecar, edit=dict(duration=b - a))), encoding='utf-8')
    with studio.db() as c:
        c.execute('INSERT INTO moments(id,session_id,created,path,start_chunk,start,end,score,text,reason,framing,beat,kept,watchlist) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                  (cid, sid, now - age, f'auto_clips/{cid}.mp4', 'a.ts', 0, b - a, 1, 'Texto de ejemplo para la búsqueda.', 'fixture', 'wide', beat, kept, watch))

# review leads
leads = [('manual', 'Marca manual desde el fotograma de la vista previa.', KAI / 'a000_000012.ts', 'a' * 32, 'good', 'missed'),
         ('visual', 'Cambios de imagen sostenidos cerca de un pico de audio. Verifica el contexto.', RUB / 'a000_000003.ts', 'b' * 32, None, None),
         ('story', 'Historia con giro · planteamiento y desenlace en la transcripción', RUB / 'a000_000006.ts', 'b' * 32, 'context', None),
         ('visual', 'Cambios de imagen sostenidos cerca de un pico de audio. Verifica el contexto.', KAI / 'a000_000008.ts', 'a' * 32, None, None)]
for kind, reason, src, sid, verdict, coverage in leads:
    ident = studio.add_review(sid, kind, reason, 8, wall_at=now - 300)
    run(['ffmpeg', '-v', 'error', '-y', '-ss', '20', '-i', str(src), '-t', '18', '-vf', 'scale=-2:540', '-c:v', 'libx264', '-preset', 'veryfast', '-c:a', 'aac', '-movflags', '+faststart', str(studio.REVIEW_ROOT / f'{ident}.mp4')])
    with studio.db() as c:
        c.execute("UPDATE review_leads SET status='ready',duration=18 WHERE id=?", (ident,))
        if verdict:
            c.execute('INSERT INTO lead_feedback(lead_id,session_id,kind,verdict,lead_created,anchor,duration,reason,judged,coverage,wall_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                      (ident, sid, kind, verdict, now, 8, 18, reason, now, coverage, now - 300))
studio.event('a' * 32, 'capture', 'Grabando · segmento analizado')
studio.event('b' * 32, 'capture', 'Reconectado tras un corte de la fuente')
studio.STARTUP_DIR = pathlib.Path(sys.argv[1]) / 'startup'
print('fixture ready', flush=True)
uvicorn.run(studio.app, host='127.0.0.1', port=8766, lifespan='off', log_level='warning')
