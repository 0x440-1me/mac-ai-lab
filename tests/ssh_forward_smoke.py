"""Opt-in SSH forwarding acceptance test with OpenSSH and optional AsyncSSH 2.22.0.

Uses a temporary SSH server and ephemeral Ed25519 host/client keys, Linux loopback
127.0.0.2 and 127.0.0.1 to simulate separate clients on the same port. Does NOT
read existing keys, enable Remote Login, alter host settings or contact any external host.
Skip on hosts lacking an OpenSSH client, AsyncSSH, or a usable second loopback address.
The default unit tests already cover the HTTP-boundary rules without dependencies.
"""
import asyncio,sys,tempfile,threading,socket,subprocess,time,os,json,shutil
from http.client import HTTPConnection
from pathlib import Path
sys.dont_write_bytecode=True
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent))
ssh=shutil.which('ssh')
if ssh is None:
 print('SKIP: OpenSSH client not available');sys.exit(0)
try:
 import asyncssh
except ImportError:
 print('SKIP: optional AsyncSSH not installed');sys.exit(0)
with socket.socket() as s:
 try:s.bind(('127.0.0.2',0))
 except OSError:
  print('SKIP: second loopback address not available on this host');sys.exit(0)
import studio
with tempfile.TemporaryDirectory(prefix='Ribbon-AI-Lab-SSH-QA-') as d:
 root=Path(d)
 app=studio.Studio(root/'lab')
 http=studio.ThreadingHTTPServer(('127.0.0.1',0),studio.Handler);http.app=app
 threading.Thread(target=http.serve_forever,daemon=True).start()
 dashport=http.server_address[1]
 hostkey=asyncssh.generate_private_key('ssh-ed25519')
 clientkey=asyncssh.generate_private_key('ssh-ed25519')
 clientfile=root/'client'
 clientfile.write_bytes(clientkey.export_private_key('openssh'));clientfile.chmod(0o600)
 public_key=clientkey.export_public_key('openssh').strip()
 class Server(asyncssh.SSHServer):
  def begin_auth(self,username): return True
  def public_key_auth_supported(self): return True
  def validate_public_key(self,username,key): return username=='qa' and key.export_public_key('openssh').strip()==public_key
  def connection_requested(self,dest_host,dest_port,orig_host,orig_port):
   return dest_host=='127.0.0.1' and dest_port==dashport
 loop=asyncio.new_event_loop()
 threading.Thread(target=loop.run_forever,daemon=True).start()
 async def listener():
  return await asyncssh.create_server(Server,'127.0.0.1',0,server_host_keys=[hostkey])
 srv=asyncio.run_coroutine_threadsafe(listener(),loop).result(timeout=5)
 sshport=srv.get_port()
 known=root/'known_hosts'
 known.write_bytes(f'[127.0.0.1]:{sshport} '.encode()+hostkey.export_public_key('openssh'))
 cmd=[ssh,'-F','/dev/null','-N','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ExitOnForwardFailure=yes','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(known),'-i',str(clientfile),'-p',str(sshport),'-L',f'127.0.0.2:{dashport}:127.0.0.1:{dashport}','qa@127.0.0.1']
 p=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
 def call(path,headers,body=None):
  c=HTTPConnection('127.0.0.2',dashport,timeout=4)
  data=json.dumps(body) if body is not None else None
  if body is not None:headers={'Content-Type':'application/json',**headers}
  try:
   c.request('POST' if body is not None else 'GET',path,body=data,headers=headers)
   r=c.getresponse();raw=r.read();return r.status,json.loads(raw)
  finally:c.close()
 try:
  host=f'127.0.0.1:{dashport}'
  for i in range(35):
   if p.poll() is not None:raise RuntimeError(p.stderr.read().decode())
   try:
    code,data=call('/api/state',{'Host':host,'Origin':f'http://{host}'})
    break
   except OSError:time.sleep(.2)
  else:raise RuntimeError('SSH forwarded listener readiness timeout')
  assert code==200,code
  token=data['csrf']
  assert call('/api/unload',{'Host':host,'Origin':f'http://{host}','X-Lab-Token':token},{'engine':'llama'})[0]==200
  assert call('/api/state',{'Host':f'localhost:{dashport}','Origin':f'http://localhost:{dashport}'})[0]==200
  for headers in [
   {'Host':'attacker.example:8787'},
   {'Host':f'127.0.0.1:{dashport+1}'},
   {'Host':host,'Origin':'https://attacker.example'},
   {'Host':host,'Origin':f'http://127.0.0.1:{dashport+1}'},
   {'Host':host,'Sec-Fetch-Site':'cross-site'}
  ]:assert call('/api/state',headers)[0]==403,headers
  assert call('/api/unload',{'Host':host,'Origin':f'http://{host}'},{'engine':'llama'})[0]==403
  print('PASS actual OpenSSH public-key local forwarding (ephemeral SSH host/client keys, same port via 127.0.0.2); exact Host+Origin allows only matched loopback; 5 spoof/cross-site denials; CSRF mutation guard.',flush=True)
 finally:
  if p.poll() is None:p.terminate();p.wait(timeout=5)
  p.stderr.close()
  async def stop():
   srv.close();await srv.wait_closed()
  asyncio.run_coroutine_threadsafe(stop(),loop).result(timeout=5)
  loop.call_soon_threadsafe(loop.stop)
  app.unload();http.shutdown();http.server_close()
