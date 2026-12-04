"""Exact operator-approved origins, single DNS resolution, pinned TCP peer, HTTPS hostname verification."""
import hashlib,http.client,ipaddress,json,os,re,socket
from urllib.parse import urlsplit

def origin(value):
    if value not in os.getenv('AI_EVAL_JUDGE_ORIGINS','').split(',') or not re.fullmatch(r'https?://[A-Za-z0-9.-]+(?::[1-9][0-9]{0,4})?',value): raise ValueError('端点不在管理员白名单内')
    u=urlsplit(value); port=u.port or (443 if u.scheme=='https' else 80)
    if u.hostname!='127.0.0.1' and u.scheme!='https': raise ValueError('云端需要 HTTPS')
    return u,port

def resolve(value):
    u,port=origin(value); ips=[x[4][0] for x in socket.getaddrinfo(u.hostname,port,type=socket.SOCK_STREAM)]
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
