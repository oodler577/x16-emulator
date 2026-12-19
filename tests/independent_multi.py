import sys, socket, time, unittest, contextlib
from pathlib import Path
import test_modem_protocols as m

class Capacity(m.Protocols):
    def test_eight_slots(self):
        def echo(conn):
            conn.settimeout(60)
            while True:
                data=conn.recv(8192)
                if not data: return
                conn.sendall(data)
        with contextlib.ExitStack() as stack:
            servers=[stack.enter_context(m.Server(echo)) for _ in range(8)]
            # All server accepts should complete in time for their deadline.
            self.multi()
            ids=[self.connect(s.port) for s in servers]
            print("opened ids",ids,flush=True)
            self.assertEqual(len(set(ids)),8)
            with socket.socket() as rejected:
                rejected.bind(("127.0.0.1",0)); rejected.listen()
                self.c.send(f'ATC"127.0.0.1:{rejected.getsockname()[1]}"\r'.encode())
                self.assertEqual(self.line(),b"NO ANSWER")
            result=self.c.command(b"ATC0")
            for i,s in zip(ids,servers):
                self.assertIn(f"CONNECTED {i} 127.0.0.1:{s.port}".encode(),result)
            want={i&255:bytes((k+q*17)%256 for k in range(385)) for q,i in enumerate(ids)}
            for i in ids:
                self.assertTrue(self.c.command(f"ATC{i}".encode()).endswith(b"OK\r\n"))
                data=want[i&255]
                self.c.send(f"ATT{len(data)}\r".encode()+data)
                self.assertEqual(self.line(),b"OK")
            got={i&255:bytearray() for i in ids}
            deadline=time.monotonic()+30
            while any(len(got[i])<len(want[i]) for i in got) and time.monotonic()<deadline:
                notices,number,data=self.xon()
                self.assertEqual(notices,[])
                if data:
                    self.assertIn(number,got)
                    got[number].extend(data)
                    self.assertTrue(want[number].startswith(got[number]))
            self.assertEqual(got,want)
            for i in ids:
                self.assertTrue(self.c.command(f"ATH{i}".encode()).endswith(b"OK\r\n"))
            print("all eight distinct 385-byte payloads matched",flush=True)
        # Reconnect after closing all eight
        with m.Server(echo) as s:
            number=self.connect(s.port)
            self.assertGreater(number,ids[-1])
            self.assertTrue(self.c.command(f"ATH{number}".encode()).endswith(b"OK\r\n"))

class Timeout(m.Protocols):
    def test_att_timeout(self):
        def sink(conn):
            conn.settimeout(20)
            self.assertEqual(m.recv_exact(conn,3),b"abc")
            self.assertEqual(conn.recv(1),b"")
        with m.Server(sink) as s:
            self.multi()
            number=self.connect(s.port)
            self.c.send(b"ATT10\rabc")
            self.c.step(61*8000000)
            self.assertEqual(self.line(),b"ERROR")
            self.assertTrue(self.c.command(b"AT").endswith(b"OK\r\n"))
            self.assertTrue(self.c.command(f"ATH{number}".encode()).endswith(b"OK\r\n"))

if __name__=="__main__":
    suite=unittest.TestSuite([Capacity("test_eight_slots"),Timeout("test_att_timeout")])
    r=unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not r.wasSuccessful())

