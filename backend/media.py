"""Run at most one local video process, even if a request is cancelled."""
import os
import shutil
import subprocess
import threading
from pathlib import Path

_video_slot = threading.Lock()


def video_busy():
    return _video_slot.locked()


def run_video(command, **kwargs):
    """Called in a worker thread. Keep the slot until the child actually exits."""
    if command[0] == 'ffmpeg':
        # ffmpeg applies -threads to the next file, including each input decoder.
        args = ['ffmpeg', '-filter_threads', '1', '-filter_complex_threads', '1']
        for arg in command[1:-1]:
            if arg == '-i':
                args.extend(['-threads', '1'])
            args.append(arg)
        args.extend(['-threads', '4', command[-1]])
        command = args
    if os.name == 'posix' and shutil.which('nice') and shutil.which(command[0]):
        command = ['nice', '-n', '10', *command]
    with _video_slot:
        return subprocess.run(command, **kwargs)


def save_media(source, destination):
    """Accept existing byte callers, a staged output, or a spooled multipart file."""
    if isinstance(source, Path):
        shutil.copyfile(source, destination)
    elif hasattr(source, 'read'):
        source.seek(0)
        with destination.open('wb') as out:
            shutil.copyfileobj(source, out, 1024 * 1024)
    else:
        destination.write_bytes(source)
