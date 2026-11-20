"""Forward stdio MCP unchanged through an operator-established SSH tunnel."""
import os,socket,sys,threading
s=socket.create_connection(('127.0.0.1',int(sys.argv[1])),timeout=20);s.settimeout(None)
s.sendall(sys.argv[2].encode()+b'\n')
def feed():
 try:
  while True:
   data=os.read(0,65536)
   if not data:break
   s.sendall(data)
 finally:
  try:s.shutdown(socket.SHUT_WR)
  except OSError:pass
threading.Thread(target=feed,daemon=True).start()
while True:
 data=s.recv(65536)
 if not data:break
 os.write(1,data)
