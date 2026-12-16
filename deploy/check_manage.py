"""由 check-manage.sh 在两个断网容器中通过标准输入调用，仅使用虚构数据。"""

import json
import os
import secrets
import stat
import sys
import tempfile
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener


def check_reports():
    from webapp.web_editor import create_app

    password = secrets.token_urlsafe(24)
    client = create_app('/tmp/report', password=password, mode='reports').test_client()
    assert client.get('/api/health').json['data'] == {
        'app': 'qdjob-reports', 'read_only': True, 'scheduler': False,
    }
    login = client.post('/api/auth/login', json={'password': password})
    assert login.status_code == 200
    csrf = {'X-CSRF-Token': login.json['data']['csrf_token']}
    assert client.get('/run').status_code == 200
    assert client.get('/api/manage/state').status_code == 404
    assert client.post('/api/manage/restore', json={}, headers=csrf).status_code == 404
    assert client.post('/api/manage/profiles', json={'name': '演练'}, headers=csrf).status_code == 404
    assert not Path('webapp/manage_views.py').exists()
    print('报告镜像通过独立登录、只读页面和管理接口隔离检查')


def check_restore(backup):
    from webapp.web_editor import create_app

    with tempfile.TemporaryDirectory() as directory:
        password = secrets.token_urlsafe(24)
        client = create_app(directory, mode='manage', manage_password=password).test_client()
        login = client.post('/api/auth/login', json={'password': password})
        headers = {'X-CSRF-Token': login.json['data']['csrf_token']}
        assert client.get('/api/manage/state').json['data']['can_restore']
        assert client.post('/api/manage/restore', json=backup, headers=headers).status_code == 201
        assert client.get('/api/manage/export').json == backup
        for name in ('profiles.json', 'versions.json'):
            assert stat.S_IMODE((Path(directory) / name).stat().st_mode) == 0o600
        print('新工作目录恢复后再次导出，内容逐项一致，文件权限为 0600')


def check_manage(stage):
    assert stage in ('create', 'readback', 'phone')
    state = Path('/state')
    assert stat.S_IMODE((state / '.manage_auth.json').stat().st_mode) == 0o600
    for file in ('runtime/execution.py', 'runtime/scheduler.py', 'webapp/report_views.py',
                 'core/device_manager.py', 'login_data.json'):
        assert not Path(file).exists(), file
    for file in ('core/Login.py', 'core/enctrypt_qidian.py', 'core/login_data.json'):
        if stage == 'phone':
            assert Path(file).is_file() and os.statvfs(file).f_flag & os.ST_RDONLY
        else:
            assert not Path(file).exists(), file
    if stage == 'phone':
        assert Path('core/Login.py').read_bytes().startswith(b'# qdjob-offline-fixture')
    http = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
    headers = {'Content-Type': 'application/json'}

    def call(path, method='GET', data=None, status=200):
        body = None if data is None else json.dumps(data).encode()
        req = Request('http://127.0.0.1:33991' + path, data=body, headers=headers, method=method)
        try:
            response = http.open(req, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            assert response.status == status, (path, response.status, status)
            if path == '/api/manage/export':
                assert 'attachment' in response.headers['Content-Disposition']
            if response.headers.get_content_type() == 'application/json':
                assert 'no-store' in response.headers['Cache-Control']
                return json.load(response)
            return response.read().decode()

    assert call('/api/health')['data'] == {'app': 'qdjob-manage', 'read_only': False, 'scheduler': False}
    call('/api/manage/state', status=401)
    call('/api/auth/login', 'POST', {'password': '错误口令'}, 401)
    password = Path('/check-password').read_text().strip()
    auth = call('/api/auth/login', 'POST', {'password': password})
    call('/api/manage/profiles', 'POST', {'name': '演练'}, 403)
    headers['X-CSRF-Token'] = auth['data']['csrf_token']
    assert '手机验证码登录' in call('/') and 'profile-create' in call('/static/manage.js')
    for path in ('/api/run/manual', '/api/run/schedule', '/api/config'):
        call(path, 'POST', {}, 404)
    call('/api/runs', status=404)
    data = call('/api/manage/state')['data']
    assert data['login_available'] is (stage == 'phone')
    assert not data['scheduler'] and len(data['task_names']) == 10
    path = '/api/manage/profiles/demo'
    pair = {'version': '7.9.999', 'versioncode': '9001'}
    if stage == 'phone':
        assert not data['profiles']
        builtin = {'version': '7.9.420', 'versioncode': '1656'}
        call('/api/manage/profiles', 'POST', {'name': 'demo', 'version': builtin}, 201)
        demo = {'profile': 'demo', 'phone': '13800138000'}
        sent = call('/api/manage/phone/send-code', 'POST', demo)['data']
        assert sent['status'] == 'sent' and 'demo-only' not in str(sent)
        verify = dict(demo, flow_id=sent['flow_id'])
        call('/api/manage/phone/verify', 'POST', dict(verify, code='000000'), 400)
        result = call('/api/manage/phone/verify', 'POST', dict(verify, code='123456'))
        assert result['data'] == {'status': 'verified'}
        exported = str(call('/api/manage/export'))
        assert all(value not in exported for value in ('13800138000', 'demo-only', '123456', sent['flow_id']))
        call(path, 'DELETE')
        print('可选镜像依赖、三项只读挂载、模拟短信校验和导出隔离检查通过')
    elif stage == 'create':
        assert not data['profiles'] and data['can_restore']
        call('/api/manage/profiles', 'POST', {'name': 'demo', 'tasks': {'签到任务': 0}}, 400)
        assert not (state / 'profiles.json').exists()
        call('/api/manage/versions', 'POST', dict(pair, sdkversion='401'), 201)
        call('/api/manage/profiles', 'POST', {'name': 'demo', 'version': pair}, 201)
        call(path, 'PUT', {'note': '新版备注'})
        call(path + '/tasks', 'PUT', {'tasks': {'签到任务': False}})
        call('/api/manage/phone/send-code', 'POST', {'profile': 'demo', 'phone': '13800138000'}, 503)
        print('管理镜像通过真实网页启动、文件口令、权限、调度关闭、档案写入及缺少短信组件检查')
    else:
        assert data['profiles'] == [{'name': 'demo', 'note': '新版备注', 'version': pair}]
        assert data['tasks']['demo']['签到任务'] is False
        export = call('/api/manage/export')
        assert set(export) == {'schema', 'profiles', 'versions'} and len(export['versions']) == 1
        assert export['profiles'] == [dict(data['profiles'][0], tasks=data['tasks']['demo'])]
        call('/api/manage/restore', 'POST', export, 400)
        check_restore(export)
        url = '/api/manage/versions?version=7.9.999&versioncode=9001'
        call(url, 'DELETE', status=400)
        call(path, 'DELETE')
        call(url, 'DELETE')
        assert not call('/api/manage/state')['data']['profiles']
        print('重建容器后，档案、开关、版本关联保护、导出及删除均已核对')
    for name in ('profiles.json', 'versions.json'):
        assert stat.S_IMODE((state / name).stat().st_mode) == 0o600
    assert not (state / 'config.json').exists() and not (state / 'cookies').exists()
    call('/api/auth/logout', 'POST', {})
    call('/api/manage/state', status=401)


if __name__ == '__main__':
    assert os.getuid() != 0 and Path('/.dockerenv').is_file()
    assert set(os.listdir('/sys/class/net')) == {'lo'}
    if sys.argv[1] == 'report':
        check_reports()
    else:
        check_manage(sys.argv[1])
