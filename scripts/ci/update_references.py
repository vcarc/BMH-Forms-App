#!/usr/bin/env python3
"""Copy freshly captured screenshot references into the visual baseline.

Reads:  CAPTURED_DIR   the directory the visual run wrote (report.json, environment.json and the images)
        BASELINE_DIR   the baseline directory to update; it must already exist
Copies every image listed in report.json, then environment.json and report.json, over the baseline.
"""
import json
import os
import shutil
from pathlib import Path


def update(captured, baseline):
    for item in json.loads((captured / 'report.json').read_text()):
        shutil.copy2(captured / item['image'], baseline / item['image'])
    for name in ('environment.json', 'report.json'):
        shutil.copy2(captured / name, baseline / name)


if __name__ == '__main__':
    update(Path(os.environ['CAPTURED_DIR']), Path(os.environ['BASELINE_DIR']))
