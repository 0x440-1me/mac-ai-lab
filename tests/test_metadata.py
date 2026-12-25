"""Regression fixtures for bounded GGUF metadata classification."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio import card

def string(s):
    return struct.pack("<Q",len(s))+s
def field(key,typ,value):
    return string(key)+struct.pack("<I",typ)+value
def header(*fields):
    return b"GGUF"+struct.pack("<IQQ",3,1,len(fields))+b"".join(fields)
def architecture(arch):
    return field(b"general.architecture",8,string(arch))

class GGUFMetadataTests(unittest.TestCase):
    def inspect(self,contents):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"model.gguf"
            p.write_bytes(contents)
            return card(p)
    def test_vocabulary_before_architecture(self):
        count=32000
        tokens=field(b"tokenizer.ggml.tokens",9,struct.pack("<IQ",8,count)+string(b"abcdefgh")*count)
        scores=field(b"tokenizer.ggml.scores",9,struct.pack("<IQ",6,count)+b"\0"*(count*4))
        eligible,reason=self.inspect(header(tokens,scores,architecture(b"llama")))
        self.assertTrue(eligible,reason)
    def test_other_arch(self):
        self.assertFalse(self.inspect(header(architecture(b"clip")))[0])
    def test_truncated_payload(self):
        invalid=field(b"tokenizer.ggml.tokens",9,struct.pack("<IQ",8,32000)+struct.pack("<Q",2**63))
        self.assertFalse(self.inspect(header(invalid,architecture(b"llama")))[0])
    def test_unbounded_array(self):
        invalid=field(b"tokenizer.ggml.tokens",9,struct.pack("<IQ",8,1000001))
        self.assertFalse(self.inspect(header(invalid,architecture(b"llama")))[0])
    def test_empty_architecture(self):
        self.assertFalse(self.inspect(header(architecture(b"")))[0])

if __name__=="__main__":
    unittest.main()
