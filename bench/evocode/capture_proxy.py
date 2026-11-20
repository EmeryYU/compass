"""Loopback-only byte-preserving recording gateway. Never persists auth headers."""
import argparse,hashlib,http.client,http.server,json,pathlib,ssl,threading,time,urllib.parse
class Proxy(http.server.BaseHTTPRequestHandler):
 protocol_version='HTTP/1.1'
 def log_message(self,*a):pass
 def do_POST(self):self.forward()
 def do_GET(self):self.forward()
 def forward(self):
  path=self.path
  if not (path.startswith('/responses') or path.startswith('/models')):
   self.send_error(404);return
  n=int(self.headers.get('Content-Length','0'))
  body=self.rfile.read(n)
  with self.server.lock:
   self.server.counter+=1;i=self.server.counter
  prefix=self.server.output/f'{i:06d}'
  prefix.with_suffix('.request.bin').write_bytes(body)
  metadata={'id':i,'method':self.command,'path':path,'started':time.time(),'request_sha256':hashlib.sha256(body).hexdigest(),'credentials_recorded':False}
  headers={k:v for k,v in self.headers.items() if k.lower() not in ['host','connection','content-length','accept-encoding','transfer-encoding']}
  headers['Accept-Encoding']='identity';headers['Content-Length']=str(len(body))
  c=http.client.HTTPSConnection('chatgpt.com',timeout=180,context=ssl.create_default_context())
  try:
   c.request(self.command,'/backend-api/codex'+path,body=body,headers=headers)
   r=c.getresponse();metadata['status']=r.status
   self.send_response(r.status)
   for k,v in r.getheaders():
    if k.lower() in ['content-type','content-encoding']:self.send_header(k,v)
   self.send_header('Connection','close');self.end_headers();self.close_connection=True
   h=hashlib.sha256();total=0
   with prefix.with_suffix('.response.bin').open('wb') as f:
    while True:
     b=r.read1(65536)
     if not b:break
     f.write(b);h.update(b);total+=len(b)
     self.wfile.write(b);self.wfile.flush()
   metadata.update(response_sha256=h.hexdigest(),response_bytes=total)
  except Exception as e:
   metadata['error']=type(e).__name__+': '+str(e)
   self.close_connection=True
  finally:
   c.close();metadata['ended']=time.time()
   prefix.with_suffix('.meta.json').write_text(json.dumps(metadata,indent=2))
if __name__=='__main__':
 a=argparse.ArgumentParser();a.add_argument('--output',type=pathlib.Path,required=True);x=a.parse_args();x.output.mkdir(exist_ok=False,parents=True)
 s=http.server.ThreadingHTTPServer(('127.0.0.1',0),Proxy);s.output=x.output;s.lock=threading.Lock();s.counter=0
 (x.output/'ready.json').write_text(json.dumps({'port':s.server_address[1]}));print(s.server_address[1],flush=True)
 s.serve_forever()
