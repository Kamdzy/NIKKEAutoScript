# Kamdzy - command-line loop for diagnosing and recapturing en-US templates from outside NKAS
# (agent sessions, no GUI). Upstream's template_capture.py is an interactive window; this does
# the same capture headless and adds the probe/recapture steps. NKAS runs elevated, so a
# non-elevated Python gets a black or wrong-region capture and SetCursorPos fails under UIPI:
# --elevate relaunches through UAC and prints the child's output. DPI awareness must be set
# before pyautogui loads, or per-monitor-scaled coords get silently rescaled.
#
#   python dev_tools/grab_nikke.py --elevate grab --out nikke_screen.png
#   python dev_tools/grab_nikke.py probe nikke_screen.png assets/en-US/shop/ARENA_SHOP_CHECK.png
#   python dev_tools/grab_nikke.py recap nikke_screen.png --area 131 476 290 506 \
#       --file assets/en-US/shop/ARENA_SHOP_CHECK.png
#   python dev_tools/grab_nikke.py --elevate click 360 640 --after after.png
import argparse
import ctypes
import os
import subprocess
import sys
import tempfile
import time

ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR - must run before pyautogui is imported

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL = r'C:\Tools\NKAS'
GAME_CLASS = 'UnityWndClass'
CLIENT_SIZE = (720, 1280)


def find_window(title):
    import win32gui

    hwnd = win32gui.FindWindow(GAME_CLASS, title)
    if not hwnd:
        sys.exit(f'No {GAME_CLASS} window titled {title!r} found (is NIKKE running?)')
    return hwnd


def grab(title, out):
    import pyautogui
    import pywintypes
    import win32gui
    from win32api import EnumDisplayMonitors, GetMonitorInfo

    hwnd = find_window(title)
    try:
        win32gui.SetForegroundWindow(hwnd)  # in case a terminal covers the game
    except pywintypes.error as e:
        print(f'SetForegroundWindow failed, capturing anyway: {e}')
    time.sleep(0.3)
    _, _, width, height = win32gui.GetClientRect(hwnd)
    left, top = win32gui.ClientToScreen(hwnd, (0, 0))
    # pyautogui allScreens=True uses virtual-desktop coords: origin at the leftmost/topmost monitor,
    # which is negative when a secondary monitor sits left of the primary.
    monitors = [GetMonitorInfo(m[0])['Monitor'] for m in EnumDisplayMonitors()]
    min_x = min(m[0] for m in monitors)
    min_y = min(m[1] for m in monitors)
    img = pyautogui.screenshot(region=(left - min_x, top - min_y, width, height), allScreens=True)
    img.save(out)
    print(f'Saved {out} size={img.size}')
    if img.size != CLIENT_SIZE:
        print(f'WARNING: client is {img.size}, assets.py areas assume {CLIENT_SIZE}')


def click(title, x, y, after, delay):
    import win32api
    import win32con
    import win32gui

    hwnd = find_window(title)
    sx, sy = win32gui.ClientToScreen(hwnd, (x, y))
    win32api.SetCursorPos((sx, sy))
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
    time.sleep(0.1)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
    print(f'Clicked client ({x}, {y}) = screen ({sx}, {sy})')
    if after:
        time.sleep(delay)
        grab(title, after)


def load_rgb(path):
    import numpy as np
    from PIL import Image

    return np.array(Image.open(path).convert('RGB'))


def probe(live_path, template_path):
    import cv2
    import numpy as np

    live = load_rgb(live_path)
    tpl = load_rgb(template_path)
    # Stored templates are 720x1280 with everything outside the button black: crop to the content.
    ys, xs = np.where(tpl.sum(axis=2) > 0)
    if not len(ys):
        sys.exit(f'{template_path} is all black')
    x1, y1, x2, y2 = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
    tpl_crop = tpl[y1:y2, x1:x2]
    res = cv2.matchTemplate(
        cv2.cvtColor(live, cv2.COLOR_RGB2BGR), cv2.cvtColor(tpl_crop, cv2.COLOR_RGB2BGR), cv2.TM_CCOEFF_NORMED
    )
    _, score, _, (mx, my) = cv2.minMaxLoc(res)
    tpl_color = tuple(int(v) for v in tpl_crop.mean(axis=(0, 1)).round())
    live_crop = live[my : my + (y2 - y1), mx : mx + (x2 - x1)]
    live_color = tuple(int(v) for v in live_crop.mean(axis=(0, 1)).round())
    print(f'template area=({x1}, {y1}, {x2}, {y2}) color={tpl_color}')
    print(f'best match score={score:.3f} at ({mx}, {my}, {mx + x2 - x1}, {my + y2 - y1}) live color={live_color}')
    print('score below the check threshold (usually 0.85-0.96): similar colors -> stale template, recapture at the')
    print('same area; very different colors -> the element moved or upstream changed the UI, find the new area.')


def recap(live_path, area, rel_file, install):
    import numpy as np
    from PIL import Image

    x1, y1, x2, y2 = area
    live = Image.open(live_path).convert('RGB')
    if live.size != CLIENT_SIZE:
        sys.exit(f'{live_path} is {live.size}, expected {CLIENT_SIZE}')
    crop = live.crop(area)
    color = tuple(int(v) for v in np.array(crop).mean(axis=(0, 1)).round())
    canvas = Image.new('RGB', CLIENT_SIZE, (0, 0, 0))
    canvas.paste(crop, (x1, y1))
    rel_file = rel_file.replace('\\', '/').removeprefix('./')
    for root in (REPO, install):
        out = os.path.join(root, rel_file)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        canvas.save(out)
        print(f'Saved {out}')
    print('Now edit the en-US key in assets.py (keep zh-CN untouched), with a # Kamdzy - comment:')
    print(f"    area={tuple(area)}, color={color}, file='./{rel_file}'")
    print('Copy the edited assets.py to the install too, then restart nkas.exe.')


def run_elevated(argv):
    """Relaunch this script through UAC, wait, print its output and return its exit code."""
    fd, log = tempfile.mkstemp(suffix='.log', prefix='grab_nikke_')
    os.close(fd)
    # An elevated process starts in System32: pass the cwd so relative paths keep their meaning.
    child = [os.path.abspath(__file__), '--log', log, '--cwd', os.getcwd()] + argv
    env = dict(os.environ, GN_EXE=sys.executable, GN_ARGS=subprocess.list2cmdline(child))
    cmd = (
        '$p = Start-Process -Verb RunAs -Wait -PassThru -FilePath $env:GN_EXE -ArgumentList $env:GN_ARGS; '
        'exit $p.ExitCode'
    )
    code = subprocess.call(['powershell', '-NoProfile', '-Command', cmd], env=env)
    with open(log, encoding='utf-8') as f:
        sys.stdout.write(f.read())
    os.remove(log)
    return code


def main():
    parser = argparse.ArgumentParser(description='Capture, probe and recapture NIKKE en-US templates.')
    parser.add_argument(
        '--elevate', action='store_true', help='run through UAC (needed for grab/click when NKAS is elevated)'
    )
    parser.add_argument(
        '--title', default='NIKKE', help='game window title (GAME_TITLE in module/device/win/app_control.py)'
    )
    parser.add_argument('--log', help=argparse.SUPPRESS)
    parser.add_argument('--cwd', help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('grab', help='save the game client area (720x1280, the assets.py coordinate space)')
    p.add_argument('--out', default='nikke_screen.png')

    p = sub.add_parser('click', help='left-click a client coordinate')
    p.add_argument('x', type=int)
    p.add_argument('y', type=int)
    p.add_argument('--after', help='grab to this file after the click')
    p.add_argument('--delay', type=float, default=1.5, help='seconds to wait before --after')

    p = sub.add_parser('probe', help='best TM_CCOEFF_NORMED score of a stored template on a capture')
    p.add_argument('live')
    p.add_argument('template', help='stored 720x1280 template png, e.g. assets/en-US/<module>/<NAME>.png')

    p = sub.add_parser('recap', help='crop a capture into a template, saved in the repo and the install')
    p.add_argument('live')
    p.add_argument('--area', type=int, nargs=4, required=True, metavar=('X1', 'Y1', 'X2', 'Y2'))
    p.add_argument('--file', required=True, help='repo-relative path, e.g. assets/en-US/<module>/<NAME>.png')
    p.add_argument('--install', default=INSTALL)

    argv = sys.argv[1:]
    args = parser.parse_args(argv)
    if args.elevate and not ctypes.windll.shell32.IsUserAnAdmin():
        sys.exit(run_elevated([a for a in argv if a != '--elevate']))
    if args.cwd:
        os.chdir(args.cwd)
    if args.log:
        sys.stdout = sys.stderr = open(args.log, 'w', encoding='utf-8', buffering=1)

    if args.cmd == 'grab':
        grab(args.title, args.out)
    elif args.cmd == 'click':
        click(args.title, args.x, args.y, args.after, args.delay)
    elif args.cmd == 'probe':
        probe(args.live, args.template)
    elif args.cmd == 'recap':
        recap(args.live, args.area, args.file, args.install)


if __name__ == '__main__':
    main()
