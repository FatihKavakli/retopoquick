"""Turns the guide's GIFs into small H.264 MP4 videos (same size, same timing) with Blender's own FFmpeg.

    blender -b --factory-startup --python dev/gif_to_mp4.py -- OUT_DIR [--crf HIGH|MEDIUM|LOW] IN.gif [IN.gif ...]

Blender reads a GIF at 25 fps with each frame held for its own delay, so the video plays as the GIF did.
The colors go through unchanged (Standard view transform, no grading).
"""

import os
import sys

import bpy

ARGS = sys.argv[sys.argv.index('--') + 1:]
OUT = ARGS.pop(0)
CRF = 'MEDIUM'
if '--crf' in ARGS:
    i = ARGS.index('--crf'); CRF = ARGS[i + 1]; del ARGS[i:i + 2]

for src in ARGS:
    sc = bpy.context.scene
    if not sc.sequence_editor: sc.sequence_editor_create()
    se = sc.sequence_editor
    for s in list(se.strips): se.strips.remove(s)
    st = se.strips.new_movie('gif', os.path.abspath(src), channel=1, frame_start=1)
    w, h = st.elements[0].orig_width, st.elements[0].orig_height
    r = sc.render
    r.resolution_x, r.resolution_y = w - w % 2, h - h % 2
    r.resolution_percentage = 100
    r.fps, r.fps_base = round(st.fps), 1.0
    sc.frame_start, sc.frame_end = 1, st.frame_duration
    sc.view_settings.view_transform = 'Standard'
    sc.view_settings.look = 'None'
    sc.view_settings.exposure, sc.view_settings.gamma = 0.0, 1.0
    r.use_sequencer = True
    if hasattr(r.image_settings, 'media_type'): r.image_settings.media_type = 'VIDEO'     # (Blender 5: video is its own media type)
    r.image_settings.file_format = 'FFMPEG'
    f = r.ffmpeg
    f.format, f.codec = 'MPEG4', 'H264'
    f.constant_rate_factor, f.ffmpeg_preset = CRF, 'BEST'
    f.gopsize = 25
    f.audio_codec = 'NONE'
    dst = os.path.join(os.path.abspath(OUT), os.path.splitext(os.path.basename(src))[0] + '.mp4')
    r.filepath = dst
    r.use_file_extension = False
    bpy.ops.render.render(animation=True)
    print('MP4', os.path.basename(dst), f'{w}x{h}', st.frame_duration, 'frames', f'{os.path.getsize(src) / 1e6:.1f}MB ->', f'{os.path.getsize(dst) / 1e6:.2f}MB')
