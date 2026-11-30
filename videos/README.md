# Sample videos (not committed)

Put the `.mp4` files of `Video_BE.zip` → `b1_streaming/` in this folder:

```bash
unzip Video_BE.zip && cp Video_BE/b1_streaming/*.mp4 videos/
```

They are company-provided material, so everything here except this file is git-ignored.
`rtsp-sim/mediamtx.yml` maps them to `cam01` … `cam32` in file-name order
(regenerate it with `python3 scripts/gen_mediamtx.py` if the set of files changes).
