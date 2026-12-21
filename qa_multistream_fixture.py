"""Isolated UI fixture for multi-stream + review batches (no real capture)."""
import os, sys, time, json
os.environ['CLIP_DATA'] = sys.argv[1]
import studio, uvicorn

now = time.time()
with studio.db() as c:
    for i, (sid, url, title) in enumerate([('a' * 32, 'https://www.twitch.tv/rubius', 'Rubius en directo'),
                                           ('b' * 32, 'https://www.youtube.com/watch?v=LHoHInbPkk0', 'PLAYING GTA 6 (DAY 3)')]):
        c.execute('INSERT OR REPLACE INTO sessions(id,url,created,status,note,language) VALUES(?,?,?,?,?,?)', (sid, url, now - 100 + i, 'recording', 'fixture', 'es' if i == 0 else 'en'))
        c.execute('INSERT OR REPLACE INTO sources VALUES(?,?,?,?,?)', (sid, title, title.split()[0], None, now))
bid = studio.create_batch('b' * 32, 2)
folder = studio.DATA / 'live' / ('b' * 32); folder.mkdir(parents=True, exist_ok=True)
for seq, text in enumerate(['Bro what is this car', 'No way he just did that!']):
    name = f'a000_{seq:06d}.ts'
    studio.command([studio.FFMPEG, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=15', '-f', 'lavfi', '-i', 'sine=frequency=440',
                    '-t', '6', '-c:v', 'libx264', '-c:a', 'aac', '-f', 'mpegts', str(folder / name)])
    with studio.db() as c:
        c.execute("INSERT INTO chunks(session_id,name,attempt,seq,status,duration,speech) VALUES(?,?,?,?,'done',?,?)",
                  ('b' * 32, name, 0, seq, 60, json.dumps([dict(start=2, end=4, text=text)])))
    studio.preserve_for_batch('b' * 32, name)
print('batch', bid, flush=True)
uvicorn.run(studio.app, host='127.0.0.1', port=8766, lifespan='off')
