import unittest, importlib.util

class ReframeTests(unittest.TestCase):
    def r(self):
        self.assertIsNotNone(importlib.util.find_spec('reframe'), 'Reframing is not implemented')
        import reframe; return reframe
    def test_two_nearby_detections_cannot_share_one_track(self):
        r=self.r()
        tracks=[{'id':1,'box':(100,100,60,60),'seen':0.0}]
        ids=r.associate_faces(tracks,[(126,100,60,60),(104,100,60,60)],.33)
        self.assertEqual(ids,[None,1])  # reserve the existing track for its best match

    def test_stale_tracks_and_large_size_jumps_do_not_take_over_the_crop(self):
        r=self.r()
        tracks=[{'id':1,'box':(100,100,60,60),'seen':0.0},
                {'id':2,'box':(110,110,155,155),'seen':2.0}]
        self.assertEqual(r.associate_faces(tracks,[(105,100,60,60)],2.33),[None])

    def test_single_speaker_gets_close_crop_around_face(self):
        r=self.r(); face={'id':1,'box':(800,300,200,260)}
        seg=r.build_segments([{'t':0,'faces':[face],'speaking':1},{'t':1,'faces':[face],'speaking':1}],2,1920,1080)
        self.assertEqual(seg[0]['mode'],'solo')
        x,y,w,h=seg[0]['rect']
        self.assertAlmostEqual(w/h,9/16,places=2)
        self.assertLessEqual(x,900); self.assertGreaterEqual(x+ w,900)
        self.assertTrue(0<=x and x+w<=1920 and 0<=y and y+h<=1080)
    def test_faces_side_by_side_use_two_shot(self):
        r=self.r(); a={'id':1,'box':(700,300,180,240)}; b={'id':2,'box':(980,320,180,240)}
        seg=r.build_segments([{'t':0,'faces':[a,b],'speaking':1},{'t':1,'faces':[a,b],'speaking':1}],2,1920,1080)
        self.assertEqual(seg[0]['mode'],'duo')
        x,y,w,h=seg[0]['rect']; self.assertLessEqual(x,700); self.assertGreaterEqual(x+w,1160)
    def test_spread_group_falls_back_to_whole_stage(self):
        r=self.r(); faces=[{'id':i,'box':(100+i*520,200,160,220)} for i in range(4)]
        seg=r.build_segments([{'t':0,'faces':faces,'speaking':None},{'t':1,'faces':faces,'speaking':None}],2,1920,1080)
        self.assertEqual(seg[0]['mode'],'wide')
    def test_speaker_inside_group_still_gets_close_up(self):
        r=self.r(); faces=[{'id':i,'box':(100+i*520,200,160,220)} for i in range(4)]
        seg=r.build_segments([{'t':0,'faces':faces,'speaking':1},{'t':1,'faces':faces,'speaking':1}],2,1920,1080)
        self.assertIn(seg[0]['mode'],('solo','duo'))
        x,y,w,h=seg[0]['rect']; self.assertLess(w,1920)
    def test_corner_facecam_keeps_the_game_visible(self):
        r=self.r(); cam={'id':1,'box':(1600,720,150,170)}
        seg=r.build_segments([{'t':0,'faces':[cam],'speaking':1},{'t':1,'faces':[cam],'speaking':1}],2,1920,1080)
        self.assertEqual(seg[0]['mode'],'overlay')
        gx,gy,gw,gh=seg[0]['game']; cx,cy,cw,ch=seg[0]['cam']
        self.assertTrue(0<=gx and gx+gw<=1920)
        self.assertGreater(cx, 1200)                     # cam stays where it is
        self.assertAlmostEqual(cw/ch,1.5,places=1)
        self.assertLess(gx + gw, 1675)                   # gameplay window ends before the cam
    def test_overlay_edit_alternates_game_and_stacked_shots(self):
        r=self.r(); seg=[{'start':0,'end':18,'mode':'overlay','rect':(1600,720,150,170),
                          'cam':(1500,690,300,200),'game':(0,0,608,1080),'zoom':1.0}]
        out=r.alternate_overlay(seg,piece=6.0)
        self.assertGreaterEqual(len(out),3)
        layouts={s['layout'] for s in out}
        self.assertEqual(layouts,{'split','game'})
        self.assertAlmostEqual(out[0]['start'],0.0); self.assertAlmostEqual(out[-1]['end'],18.0)
    def test_overlay_graph_stack_and_slide(self):
        r=self.r(); seg=[{'start':0,'end':6,'mode':'overlay','rect':(1500,690,300,200),
                          'cam':(1500,690,300,200),'game':(0,0,608,1080),'zoom':1.0,'layout':'split'}]
        graph,_=r.ffmpeg_graph(seg,'c.ass')
        self.assertIn('gblur',graph); self.assertIn('overlay=',graph)
        self.assertIn("if(lt(t,",graph)                    # animated slide
        self.assertNotIn('scale=720:520:force_original_aspect_ratio=increase,crop=720:520,crop=',graph)
    def test_talking_shot_pushes_in_with_per_frame_scale(self):
        r=self.r(); seg=[{'start':0,'end':6,'mode':'solo','rect':(600,200,540,960),'zoom':1.14},{'start':6,'end':9,'mode':'wide','rect':(0,0,1920,1080),'zoom':1.0}]
        graph,_=r.ffmpeg_graph(seg,'sub.ass')
        self.assertIn('eval=frame',graph)
        self.assertEqual(graph.count('eval=frame'),1)   # wide shots stay still
        self.assertIn('0.02333',graph)                  # (1.14-1)/6 per second
    def test_zoom_policy_pushes_in_on_people_only(self):
        r=self.r()
        self.assertEqual(r.zoom_for('wide',10),1.0)
        self.assertGreater(r.zoom_for('solo',10),1.1)
        self.assertGreater(r.zoom_for('duo',10),1.0)
        self.assertLessEqual(r.zoom_for('solo',10),1.2)
    def test_far_apart_people_never_get_a_sliced_two_shot(self):
        r=self.r(); a={'id':1,'box':(180,300,180,240)}; b={'id':2,'box':(1500,300,180,240)}
        seg=r.build_segments([{'t':0,'faces':[a,b],'speaking':1},{'t':1,'faces':[a,b],'speaking':1}],2,1920,1080)
        self.assertEqual(seg[0]['mode'],'solo')
        x,y,w,h=seg[0]['rect']; self.assertLessEqual(x,180); self.assertGreaterEqual(x+w,360)
    def test_no_faces_is_wide_not_crash(self):
        r=self.r(); seg=r.build_segments([{'t':0,'faces':[],'speaking':None}],2,1920,1080)
        self.assertEqual(seg[0]['mode'],'wide')
    def test_segments_are_contiguous_and_respect_minimum_hold(self):
        r=self.r(); f1={'id':1,'box':(400,300,200,260)}; f2={'id':2,'box':(1400,300,200,260)}
        frames=[{'t':0,'faces':[f1],'speaking':1},{'t':1,'faces':[f1],'speaking':1},
                {'t':1.2,'faces':[f2],'speaking':2},{'t':1.4,'faces':[f2],'speaking':2},
                {'t':3,'faces':[f2],'speaking':2}]
        seg=r.build_segments(frames,4,1920,1080,min_hold=1.2)
        self.assertAlmostEqual(seg[0]['start'],0)
        self.assertAlmostEqual(seg[-1]['end'],4)
        for a,b in zip(seg,seg[1:]): self.assertAlmostEqual(a['end'],b['start'])
        self.assertGreaterEqual(min(s['end']-s['start'] for s in seg),1.0)
    def test_graph_contains_one_branch_per_segment_and_phone_size(self):
        r=self.r(); seg=[{'start':0,'end':2,'mode':'solo','rect':(600,200,540,960)},{'start':2,'end':4,'mode':'wide','rect':(0,0,640,360)}]
        graph,out=r.ffmpeg_graph(seg,'sub.ass')
        self.assertEqual(graph.count('[0:v]trim='),2)
        self.assertEqual(graph.count('[0:a]atrim='),2)
        self.assertEqual(graph.count('crop=540:960:600:200'),1)
        self.assertIn('gblur',graph)          # wide shot gets a filled frame, not black bars
        self.assertIn('concat=n=2:v=1:a=0',graph)
        self.assertIn('concat=n=2:v=0:a=1',graph)   # audio follows the same cuts
        self.assertIn('atrim=',graph)
        self.assertIn('720:1280',graph)
        self.assertIn('ass=filename=sub.ass',graph)
        self.assertEqual(out,('vout','ac'))

if __name__=='__main__': unittest.main()
