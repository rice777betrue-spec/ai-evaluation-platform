"""Exact operator-approved origins, single DNS resolution, pinned TCP peer, HTTPS hostname verification."""
import hashlib,http.client,ipaddress,json,os,re,socket
from urllib.parse import urlsplit

ZHIPU_ORIGIN = 'https://open.bigmodel.cn'
ZHIPU_BASE = ZHIPU_ORIGIN + '/api/paas/v4'
LAN_NETWORKS = tuple(map(ipaddress.ip_network, ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')))


def base_parts(value):
    # Parse a base, never an arbitrary request URL. Compare exactly the same tuple we dispatch.
    match = re.fullmatch(r'(https?://[A-Za-z0-9.-]+(?::[1-9][0-9]{0,4})?)((?:/[a-zA-Z0-9._~-]+)*)/?', value)
    if not match or len(value)>240:
        raise ValueError('请粘贴 API 基础地址，不含账号、密码、查询参数或片段。')
    host, path = match.groups(); host = host.lower(); u = urlsplit(host)
    if any(segment in ('.','..') for segment in path.split('/')) or not u.hostname or u.port == 0:
        raise ValueError('API 地址的路径或端口无效。')
    if u.hostname=='localhost': host = host.replace('://localhost','://127.0.0.1',1)
    path = path.removesuffix('/chat/completions')
    return host, path or ('/api/paas/v4' if host == ZHIPU_ORIGIN else '/v1')


def api_path(value, resource):
    assert resource in ('models','chat/completions')
    return base_parts(value)[1] + '/' + resource


def local_grants():
    # Operator-owned, outside the web root; no HTTP write route. Changes take effect per request.
    from pathlib import Path
    filename = os.getenv('AI_EVAL_JUDGE_APPROVAL_FILE')
    if not filename: return []
    try:
        with Path(filename).open('r', encoding='utf-8-sig') as f: text=f.read(65537)
    except (OSError, UnicodeError): return []
    return text.splitlines() if len(text)<=65536 else []


def granted(parts, entries):
    for entry in entries:
        try:
            if base_parts(entry.strip()) == parts: return True
        except ValueError: pass
    return False


def lan_ip(address):
    try: ip = ipaddress.IPv4Address(address)
    except ValueError: return False
    return any(ip in network for network in LAN_NETWORKS)


def origin(value):
    parts = base_parts(value); host, _ = parts
    u=urlsplit(host); port=u.port or (443 if u.scheme=='https' else 80)
    if not 1 <= port <= 65535: raise ValueError('服务端口无效。')
    lan = lan_ip(u.hostname)
    var = 'AI_EVAL_JUDGE_LAN_ORIGINS' if lan else 'AI_EVAL_JUDGE_ORIGINS'
    if not granted(parts, os.getenv(var,'').split(',') + local_grants()):
        raise ValueError('这个 API 地址尚未获准连接，未发送密钥。请展开「首次使用新地址」查看批准方法。')
    if not lan and u.hostname!='127.0.0.1' and u.scheme!='https': raise ValueError('公网服务必须使用 HTTPS。')
    return u,port


def resolve(value):
    u,port=origin(value)
    if lan_ip(u.hostname): return u,port,u.hostname
    ips=[x[4][0] for x in socket.getaddrinfo(u.hostname,port,type=socket.SOCK_STREAM)]
    if not ips or (u.hostname!='127.0.0.1' and any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast for ip in ips)): raise ValueError('端点解析到非公网地址')
    if u.hostname=='127.0.0.1' and set(ips)!={'127.0.0.1'}: raise ValueError('回环地址不一致')
    return u,port,ips[0]

def connection(value):
    u,port,ip=resolve(value); cls=http.client.HTTPSConnection if u.scheme=='https' else http.client.HTTPConnection
    conn=cls(u.hostname,port,timeout=12)
    # Certificate and Host use the original hostname; connect uses only the vetted numeric peer.
    conn._create_connection=lambda address,timeout,source_address: socket.create_connection((ip,port),timeout,source_address)
    return conn

def public_payload(data):
    canonical=json.dumps({k:data[k] for k in ('model','criteria','input','output','materials') if k in data},ensure_ascii=False,sort_keys=True,separators=(',',':'))
    return hashlib.sha256(canonical.encode()).hexdigest() in os.getenv('AI_EVAL_PUBLIC_MATERIAL_HASHES','').split(',')
