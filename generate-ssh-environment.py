#!/usr/bin/env python3
"""Validate the environment file and atomically install an sshd SetEnv drop-in."""

import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile


ENVIRONMENT = Path('/root/.environment.conf')
SSH_CONFIG = Path('/etc/ssh/sshd_config')
SSH_DIR = Path('/etc/ssh/sshd_config.d')
SSH_ENV = SSH_DIR / '99-testagent-cloud-env.conf'
INCLUDE = 'Include /etc/ssh/sshd_config.d/*.conf'
NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
ASSIGNMENT = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=(.*)')


def fail(message):
    print(f'[generate-ssh-environment] {message}', file=sys.stderr)
    sys.exit(1)


def parse_environment():
    if ENVIRONMENT.is_symlink() or not ENVIRONMENT.is_file():
        fail('环境文件类型非法')
    values = {}
    for number, line in enumerate(ENVIRONMENT.read_text(encoding='utf-8').split('\n'), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        match = ASSIGNMENT.fullmatch(line)
        if not match or any(ord(c) < 32 or ord(c) == 127 for c in line):
            fail(f'环境文件第 {number} 行格式非法')
        name, value = match.groups()
        result = []
        index = 0
        while index < len(value):
            if value[index] == '\\' and index + 1 < len(value) and value[index + 1] in '$\\':
                result.append(value[index + 1])
                index += 2
            elif value[index] == '$':
                if index + 1 < len(value) and value[index + 1] == '{':
                    end = value.find('}', index + 2)
                    ref = value[index + 2:end] if end != -1 else ''
                    index = end + 1 if end != -1 else len(value)
                    if not NAME.fullmatch(ref):
                        fail(f'环境文件第 {number} 行引用非法')
                else:
                    ref_match = NAME.match(value, index + 1)
                    if not ref_match:
                        fail(f'环境文件第 {number} 行引用非法')
                    ref = ref_match.group()
                    index = ref_match.end()
                if ref in values:
                    expanded = values[ref]
                elif ref == 'PATH' and os.environ.get('PATH'):
                    expanded = os.environ['PATH']
                else:
                    fail(f'环境文件第 {number} 行引用未定义变量')
                if any(ord(c) < 32 or ord(c) == 127 for c in expanded):
                    fail(f'环境文件第 {number} 行引用包含控制字符')
                result.append(expanded)
            else:
                result.append(value[index])
                index += 1
        values[name] = ''.join(result)
    return values


def main():
    values = parse_environment()
    if SSH_DIR.is_symlink() or (SSH_DIR.exists() and not SSH_DIR.is_dir()):
        fail('SSHD 配置目录类型非法')
    if SSH_ENV.is_symlink() or (SSH_ENV.exists() and not SSH_ENV.is_file()):
        fail('SSHD 环境配置文件类型非法')
    if SSH_CONFIG.is_symlink() or not SSH_CONFIG.is_file():
        fail('SSHD 主配置类型非法')
    SSH_DIR.mkdir(mode=0o755, exist_ok=True)
    config = SSH_CONFIG.read_text(encoding='utf-8')
    lines = config.splitlines(keepends=True)
    includes = []
    in_match = False
    for index, line in enumerate(lines):
        parts = line.split('#', 1)[0].split()
        if parts and parts[0].lower() == 'match':
            in_match = True
        if not in_match and len(parts) == 2 and parts[0].lower() == 'include' and parts[1] == '/etc/ssh/sshd_config.d/*.conf':
            includes.append(index)
    if not includes:
        lines.insert(0, INCLUDE + '\n')
        includes = [0]

    # sshd reads a single SetEnv directive; quote and escape each value separately.
    entries = []
    for name, value in values.items():
        escaped = value.replace('\\', '\\\\').replace('"', '\\"')
        entries.append(f'{name}="{escaped}"')
    generated = 'SetEnv ' + ' '.join(entries) + '\n' if entries else ''

    # Validate with a private copy of the include directory, excluding the old drop-in.
    with tempfile.TemporaryDirectory(prefix='.sshd-env-', dir='/etc/ssh') as tmp:
        directory = Path(tmp)
        for path in SSH_DIR.glob('*.conf'):
            if path.name != SSH_ENV.name:
                (directory / path.name).symlink_to(path)
        candidate = directory / SSH_ENV.name
        candidate.write_text(generated, encoding='utf-8')
        candidate.chmod(0o600)
        test_lines = lines.copy()
        for index in includes:
            test_lines[index] = f'Include {directory}/*.conf\n'
        test_config = directory / 'sshd_config'
        test_config.write_text(''.join(test_lines), encoding='utf-8')
        if subprocess.run(['/usr/sbin/sshd', '-t', '-f', str(test_config)],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            fail('SSHD 配置校验失败')

        # Both temporary files reside on the target filesystem for atomic replacement.
        fd, temporary = tempfile.mkstemp(prefix='.99-testagent-cloud-env.', dir=SSH_DIR)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as output:
                output.write(generated)
            os.chmod(temporary, 0o600)
            main_changed = ''.join(lines) != config
            rollback = None
            if main_changed:
                fd, rollback = tempfile.mkstemp(prefix='.sshd-config-backup-', dir=SSH_CONFIG.parent)
                with os.fdopen(fd, 'w', encoding='utf-8') as output:
                    output.write(config)
                os.chmod(rollback, stat.S_IMODE(SSH_CONFIG.stat().st_mode))
                fd, main_temp = tempfile.mkstemp(prefix='.sshd-config-', dir=SSH_CONFIG.parent)
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as output:
                        output.write(''.join(lines))
                    os.chmod(main_temp, stat.S_IMODE(SSH_CONFIG.stat().st_mode))
                    os.replace(main_temp, SSH_CONFIG)
                finally:
                    if os.path.exists(main_temp):
                        os.unlink(main_temp)
            try:
                os.replace(temporary, SSH_ENV)
            except OSError:
                if rollback is not None:
                    os.replace(rollback, SSH_CONFIG)
                raise
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
            if 'rollback' in locals() and rollback is not None and os.path.exists(rollback):
                os.unlink(rollback)
    print('[generate-ssh-environment] SSHD 环境配置已生成并通过校验')


if __name__ == '__main__':
    try:
        main()
    except (OSError, UnicodeError, ValueError) as error:
        fail(f'SSHD 环境配置生成失败: {error}')
