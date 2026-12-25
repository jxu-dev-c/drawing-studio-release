"""Generate system LaunchDaemons without embedding any credentials in public plists."""
from pathlib import Path
import plistlib
import sys

ROOT = Path('/Library/DrawingStudio')
APP = ROOT / 'app'
CONFIG = ROOT / 'config'
DATA = ROOT / 'data'
DEPLOY = ROOT / 'deploy'
USER = '_drawingstudio'
PYTHON = str(APP / '.venv/bin/python')
PATH = str(APP / 'bin') + ':/opt/homebrew/opt/ffmpeg-full/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin'
# A separate UID alone can still read world-readable files in personal home directories.
SANDBOX = ['/usr/bin/sandbox-exec', '-p',
           '(version 1)(allow default)(deny file-read* file-write* (subpath "/Users"))']


def jobs():
    yield 'backend', [PYTHON, '-m', 'uvicorn', 'backend.main:app',
                      '--host', '127.0.0.1', '--port', '8790', '--workers', '1',
                      '--proxy-headers', '--forwarded-allow-ips', '127.0.0.1', '--no-access-log',
                      # Open event streams would otherwise keep the old process alive during an update.
                      '--timeout-graceful-shutdown', '8'], {
        'DRAWING_DATA': str(DATA),
        'DRAWING_DEPLOY_STATUS': str(DEPLOY / 'status.json'),
        'DRAWING_AUTH_MODE': 'access',
        'DRAWING_SERVICE_CONFIG': str(CONFIG / 'service.json'),
        'DRAWING_GOOGLE_CLIENT_FILE': str(CONFIG / 'google-oauth-client.json'),
        'DRAWING_COLAB_CREDENTIALS': str(CONFIG / 'private/colab.json'),
        'DRAWING_DRIVE_CREDENTIALS': str(CONFIG / 'private/drive.json'),
    }
    yield 'tunnel', ['/opt/homebrew/bin/cloudflared', 'tunnel', '--no-autoupdate', 'run',
                     '--token-file', str(CONFIG / 'tunnel.token')], {}
    yield 'backup', [PYTHON, str(APP / 'ops/macos/backup.py'), 'create', str(ROOT)], {}


def updater():
    # Root is needed to replace root-owned code and restart the service. The script uses only
    # tools shipped with macOS as root, and is never replaced by an update.
    return {
        'Label': 'org.drawingstudio.updater',
        'ProgramArguments': ['/bin/bash', str(DEPLOY / 'update.sh')],
        'EnvironmentVariables': {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin'},
        'WorkingDirectory': '/', 'Umask': 0o077, 'ProcessType': 'Background',
        'RunAtLoad': True, 'StartInterval': 120,
        'StandardErrorPath': str(DEPLOY / 'update.log'),
    }


def generate(directory):
    directory.mkdir(mode=0o700, exist_ok=True)
    (directory / 'org.drawingstudio.updater.plist').write_bytes(plistlib.dumps(updater()))
    for name, command, env in jobs():
        label = 'org.drawingstudio.' + name
        job = {
            'Label': label, 'UserName': USER, 'GroupName': USER,
            'WorkingDirectory': str(APP), 'ProgramArguments': SANDBOX + command,
            'EnvironmentVariables': {
                'PATH': PATH, 'HOME': str(DATA), 'TMPDIR': str(DATA / 'tmp'),
                'PYTHONDONTWRITEBYTECODE': '1', 'PYTHONNOUSERSITE': '1', **env,
            },
            'Umask': 0o077, 'ProcessType': 'Background', 'ThrottleInterval': 15,
            'StandardErrorPath': str(DATA / (name + '.log')),
        }
        if name == 'backup':
            job['StartCalendarInterval'] = {'Hour': 3, 'Minute': 15}
        else:
            job.update(RunAtLoad=True, KeepAlive=True)
        (directory / (label + '.plist')).write_bytes(plistlib.dumps(job))


if __name__ == '__main__':
    generate(Path(sys.argv[1]))
