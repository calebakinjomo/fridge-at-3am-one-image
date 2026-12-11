# One Image: The Fridge at 3 A.M.

![competition](https://make.fun/badge/u-nenkmaulana98-ops-one-image-the-fridge-at-3-a-m-fff7da1d.svg)
![rank](https://make.fun/badge/u-nenkmaulana98-ops-one-image-the-fridge-at-3-a-m-fff7da1d/calebakinjomo/fridge-at-3am-one-image/rank.svg)
![reward](https://make.fun/badge/u-nenkmaulana98-ops-one-image-the-fridge-at-3-a-m-fff7da1d/calebakinjomo/fridge-at-3am-one-image/reward.svg)

Entry for the make.fun bounty
[One Image: The Fridge at 3 A.M.](https://make.fun/bounty/u-nenkmaulana98-ops-one-image-the-fridge-at-3-a-m-fff7da1d)

It's 3 a.m. (the clock says so). Inside the fridge, under the warm bulb,
four groceries are playing poker on a dinner plate: a cheese wedge in
sunglasses giving nothing away, a pickle leaning out of its jar, an egg
in a green dealer's visor running the table, and a ketchup bottle
sweating over a bad hand, cards shaking. A milk carton stands guard with
a flashlight. The cake in the corner, one slice missing, is pretending
to sleep. It was never touched.

## How it works

`main.py` is pure Python 3 standard library — no PIL, no network. It
contains a tiny hand-written rasterizer (framebuffer, alpha blending,
rects, ellipses, polygons, thick lines, arcs, radial glows) that draws
the scene at 2048×2048, box-downsamples to 1024×1024 for antialiasing,
and encodes the PNG with `zlib` + `struct`. Fully deterministic:
byte-identical output on every run.

## Run

```sh
python3 main.py            # writes /output/entry.png
python3 main.py out.png    # or an explicit path
```

Output: PNG, 1024×1024, well under 1 MiB, ~7 seconds.
