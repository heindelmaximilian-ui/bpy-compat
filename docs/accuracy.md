# How accurate is bpy-compat?

## Is the API data right?

The data for 2.93 to 5.3 was collected from those 18 Blender releases by asking each of them what exists. For 2.83 to
2.92 it relies on documentation.

[tools/verify_index.py](../tools/verify_index.py) compares every fact in the index with a running Blender. In 4.3 to 5.3
these are about 45,000 facts per version, and it found nothing that the index calls missing although Blender has it. The
one exception is an operator class that exists in 5.2.2 but not in the later 5.2 release the data comes from.

## Are the predictions right?

[tests/blender](../tests/blender) holds 361 statements that were *executed* in real Blenders: all of them in 4.3 to 5.3,
about 300 in 3.6 and 4.2, and 79 in 3.2 to 3.5, 4.0 and 4.1. The test suite checks that every prediction matches what
happened. Statements that failed for reasons other than the version were removed from the suite.

Blender's own scripts should fit their own version. For the seven releases from 4.3 to 5.3 bpy-compat reports 57 lines in
about 5,400 files. This check once revealed an error in the index, which is fixed. What is left are names that the same
Blender confirms as missing, mostly leftovers in code that never runs, and one real bug: "Reload Images" of the bundled
Node Wrangler fails with a `TypeError` in Geometry Nodes since 5.2.

In the code of 359 public repositories bpy-compat names 1,540 different things that are missing in 5.3. Asked directly,
Blender 5.3 confirmed 1,429 of them and contradicted none. The other 111 are not names that can be looked up, such as
context overrides; the statements above cover each kind of them.

## Is protected code left alone?

A wrong report is therefore most likely one about code that the add-on already protects in a way bpy-compat does not
understand. To see how often that happens, it was run on add-ons it had never been tried on, and findings were reviewed by
reading the code, at most 3 per add-on:

| Round | Add-ons | Reviewed | Right | Wrong | Unclear |
| --- | --- | --- | --- | --- | --- |
| 1 | 60 | 35 | 30 | 3 | 2 |
| 2 | 70 | 40 | 40 | 0 | 0 |
| 3 | 88 | 45 | 39 | 5 | 1 |
| 4 | 127 | 45 | 36 | 9 | 0 |
| 5 | 128 | 45 | 40 | 3 | 2 |

Rounds before these were worse, up to two fifths wrong, and are the reason for many of the version checks it understands
today. Every round used add-ons that no earlier round had seen. In the last three rounds, 17 of 135 reviewed reports were
wrong, about one in eight.

Between rounds 2 and 3 several kinds of findings were added, and four of the five wrong reports in round 3 came from them.
In most wrong reports, the add-on asked Blender for the name first, in a way bpy-compat did not understand. In round 4 that
was often a small function such as `def is_new(scene): return hasattr(scene, "compositing_node_group")`. After each round
the causes were fixed. Three wrong reports from rounds 4 and 5 remain, because the version check is somewhere else than the
code it protects: in the function that calls it, or in the one that chose the object.

## What does it miss?

231 commits from public repositories whose message mentions a fix for a newer Blender were checked in the state before the
fix. In 132 of them bpy-compat reports a problem at the repaired place, in 99 it does not. Many of those 99 repair
something it cannot know, such as NumPy changes, deprecation warnings, version numbers in the manifest or new features;
others are breaks it really misses, mostly on objects whose type it cannot work out. Reading the missed commits led to
improvements that raised the number from 108, so it is not an independent measurement.
