import sys,socket,threading,time
import test_modem_protocols as m
import unittest
class Reset(m.Protocols):
    def test_characterize(self):
        for drain in (False,True):
            self.multi()
            events=[]; received=bytearray()
            payload=b"short"+bytes(195)
            def echo(conn):
                try:
                    while True:
                        b=conn.recv(256)
                        if not b: events.append("EOF"); break
                        received.extend(b)
                        conn.sendall(b)
                except ConnectionResetError: events.append("RST")
            with m.Server(echo) as s:
                num=self.connect(s.port)
                self.c.send(b"ATT200\r"+payload)
                self.assertEqual(self.line(),b"OK")
                # Wait for the host to have received the complete accepted payload.
                deadline=time.monotonic()+5
                while len(received)<len(payload) and time.monotonic()<deadline:
                    self.c.step()
                    time.sleep(.001)
                self.assertEqual(received,payload)
                if drain:
                    got=bytearray()
                    while len(got)<len(payload):
                        _,_,buf=self.xon()
                        got.extend(buf)
                    self.assertEqual(got,payload)
                self.c.send(b"ATZ\r")
                self.until(b"OK\r\n")
            print("drained",drain,"host received",len(received),"close",events,flush=True)

if __name__=="__main__":
    r=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([Reset("test_characterize")]))
    sys.exit(not r.wasSuccessful())

