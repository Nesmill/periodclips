# PeriodClips — rules for stream clips (GTA 6 and similar)

Built from what worked and what failed in "I Let AI Make 97 GTA 6 Clips. The Views Were Brutal"
(AI School, 20 Nov 2026): 97 clips made in 3 h, 12 posted, most got 1–300 views; the one hit
(3,700) was a **comparison nobody had made** — two streamers reacting to the same scene.
YouTube said on 1 Oct 2026 that Shorts favour original videos, and that small edits or the same
template on every clip do **not** make a repost original.

## The 3 rules
1. **The footage is not ours.** It belongs to the streamer and to Rockstar. Credit the creator in
   the caption, prefer creators/campaigns that ask for clips, and keep trailer music or licensed
   songs out (they get claimed). Credit is not permission.
2. **One moment per clip, 10–15 seconds, first word at the start.** No intro, no setup, no
   dead air: the first spoken word lands in the first 0.6 s. Comparisons may run up to 30 s.
3. **Add something of our own.** Every clip carries at least one of:
   - **Comparison** — two or more streamers in the same scene / same mission / same topic
     (strongest; this is what got the views);
   - **Verdict** — our own take at the end (a ranking, a call, a question to the audience);
   - **Translation** — subtitles in another language than the speaker (e.g. EN → ES).

## Picking moments
- Loud ≠ funny. Use the loudness peaks *and* read the transcript for dry jokes.
- Check the frames at both ends of every cut: drop pause menus, loading screens, black fades.
- In-game dialogue is already subtitled on screen; caption the streamer, not the game
  (unless the game line *is* the moment and the on-screen text is too small at 9:16).
- Drop clips that are too dark, too weak, or a repeat of one we already made.
- Look for overlaps across creators first (same mission, same Easter egg, same animal, same
  topic like "how long they stayed awake"): that is where comparisons come from.

## Format
- 1080×1920, 30 fps, x1.17 speed, loudness −14 LUFS (±2).
- Gameplay with facecam: cam on top, game in the middle, word-by-word captions below.
- Full-screen camera (IRL): crop follows the face; start cuts where the streamer is seated.
- Hook title for the first ~3 s; your brand (`brand` in settings.json) and source credit on screen.
- Do not reuse the exact same look on everything: rotate punch-in colours, vary hook wording.

## Before posting
- Run `tools/clip_check.py <id>` → **SHIP** or **FIX** (length, dead air, loudness, darkness,
  original element, caption credit). Then look at the frames.
- Approval + explicit confirmation of destination, text and rights in the send dialog. Never auto-post.
