import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.utils import ms_to_time, srt_time

assert ms_to_time(0) == '00:00:00.000'
assert ms_to_time(3723456) == '01:02:03.456'
assert srt_time(3723456) == '01:02:03,456'
assert ms_to_time(-1) == '00:00:00.000'
print('utility tests passed')
