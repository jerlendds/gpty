"""Compare native PoW with captured proofs and an independent JS reference."""
import base64
import json
from pathlib import Path
import random
import shutil
import subprocess
import unittest

from src import _pow
from src.pow import config_from_requirements, config_json, ProofOfWork, solve

# Pure algorithm copied from the captured ePt/N$/aPt._runCheck definitions.
# No captured bundle, VM payload, network code, or browser code is executed.
REFERENCE = r'''
const fs = require('node:fs');
const inputs = JSON.parse(fs.readFileSync(0, 'utf8'));
function ePt(e) {let t=2166136261;for(let n=0;n<e.length;n++)t^=e.charCodeAt(n),t=Math.imul(t,16777619)>>>0;return t^=t>>>16,t=Math.imul(t,2246822507)>>>0,t^=t>>>13,t=Math.imul(t,3266489909)>>>0,t^=t>>>16,(t>>>0).toString(16).padStart(8,'0')}
function encode(v) {return Buffer.from(JSON.stringify(v),'utf8').toString('base64')}
console.log(JSON.stringify(inputs.map(x=>{
 const c=JSON.parse(x.config);
 c[3]=x.nonce;c[9]=Math.round(x.elapsed);
 const encoded=encode(c);
 const check=ePt(x.seed+encoded).substring(0,x.difficulty.length)<=x.difficulty ? encoded+'~S':null;
 return {hash:ePt(x.seed),json:JSON.stringify(JSON.parse(x.config)),check};
})));
'''


class PowTests(unittest.TestCase):
    def test_all_ten_captured_proofs_byte_for_byte(self):
        har = Path(__file__).resolve().parents[1] / 'src/chatgpt.com_Archive [26-09-06 13-25-26].har'
        if not har.exists():
            self.skipTest('Optional historical capture is not installed')
        entries = json.loads(har.read_text())['log']['entries']
        prepares = {}
        checked = 0
        for entry in entries:
            path = entry['request']['url'].split('?')[0]
            if path.endswith('/chat-requirements/prepare'):
                response = json.loads(entry['response']['content']['text'])
                prepares[response['prepare_token']] = response
            if not path.endswith('/chat-requirements/finalize'):
                continue
            body = json.loads(entry['request']['postData']['text'])
            captured = body['proofofwork']
            config = json.loads(base64.b64decode(captured[7:-2]))
            challenge = prepares[body['prepare_token']]['proofofwork']
            encoded = _pow.run_check(challenge['seed'], challenge['difficulty'], config_json(config),
                                     config[3], config[9])
            # Never let unittest print captured token contents on failure.
            self.assertTrue(encoded is not None and 'gAAAAAB' + encoded == captured,
                            f'Captured proof {checked} did not reproduce byte-for-byte')
            self.assertTrue(_pow.verify(challenge['seed'], challenge['difficulty'], captured))
            checked += 1
        self.assertEqual(checked, 10)

    @unittest.skipUnless(shutil.which('node'), 'Node is needed for the independent JS parity check')
    def test_javascript_parity(self):
        rng = random.Random(19)
        edge = [0.0, -0.0, 1e-7, 1e-6, 1e20, 1e21, 9007199254740993,
                '\ud800', '\udfff', '\ud83d\ude00', 'é\n😀\u2028\u2029\x00', None, True]
        cases = []
        for i in range(120):
            config = [edge[j % len(edge)] for j in range(25)]
            config[0] = rng.uniform(-1e25, 1e25)
            config[1] = edge[i % len(edge)]
            cases.append({'config':config_json(config), 'nonce':i,
                          'elapsed':[0, 0.49999999999999994, 0.5, 1.5, 3.49][i % 5],
                          'seed':['seed', 'é😀', '', '𐀀test'][i % 4],
                          'difficulty':['0', 'ffffffff', '', '05f', '000000000'][i % 5]})
        result = subprocess.run(['node','-e',REFERENCE], input=json.dumps(cases), text=True,
                                capture_output=True, check=True)
        expected = json.loads(result.stdout)
        for case, js in zip(cases, expected):
            self.assertEqual(_pow.hash_text(case['seed']), js['hash'])
            self.assertEqual(_pow.stringify_config(case['config']), js['json'])
            self.assertEqual(_pow.run_check(case['seed'],case['difficulty'],case['config'],
                                            case['nonce'],case['elapsed']), js['check'])

    def test_search_starts_at_zero_and_includes_last_attempt(self):
        config = [0] * 25
        seed, difficulty = 'search-seed', '00'
        first = next(i for i in range(10000) if _pow.run_check(seed,difficulty,config_json(config),i,0))
        self.assertGreater(first, 0)
        failure = solve(seed,difficulty,config,elapsed_ms=0,max_attempts=first)
        self.assertEqual(failure, 'gAAAAABwQ8Lk5FbGpA2NcR9dShT6gYjU7VxZ4DImUi')
        found = solve(seed,difficulty,config,elapsed_ms=0,max_attempts=first+1)
        self.assertEqual(found,'gAAAAAB'+_pow.run_check(seed,difficulty,config_json(config),first,0))

    def test_real_clock_solve(self):
        proof = solve('seed', '0f', [0] * 25)
        self.assertTrue(_pow.verify('seed', '0f', proof))
        config = json.loads(base64.b64decode(proof[7:-2]))
        self.assertGreaterEqual(config[3], 0)
        self.assertGreaterEqual(config[9], 0)
        self.assertEqual(_pow.MAX_ATTEMPTS, 500000)

    def test_requirement_blocking_and_no_mutation(self):
        config = [0] * 25
        config[3] = 55
        p = _pow.requirements_token_blocking(config_json(config), elapsed_ms=0.25)
        decoded = config_from_requirements(p)
        self.assertEqual(decoded[3],1)
        self.assertEqual(decoded[9],0.25)
        self.assertFalse(p.endswith('~S'))
        self.assertEqual(config[3],55)

    def test_seed_cache_and_optional_challenges(self):
        engine = ProofOfWork()
        for challenge in [{}, {'proofofwork':{'required':False}},
                          {'proofofwork':{'required':True,'seed':5,'difficulty':'f'}}]:
            self.assertIsNone(engine.get_enforcement_token(challenge,[0]*25))
        challenge = {'proofofwork':{'required':True,'seed':'cache-seed','difficulty':'ffffffff'}}
        token = engine.get_enforcement_token(challenge,[0]*25,elapsed_ms=0)
        challenge['proofofwork']['difficulty']='00000000'
        self.assertEqual(engine.get_enforcement_token(challenge,[1]*25,elapsed_ms=1,max_attempts=0),token)

    def test_validation(self):
        for config in ['{}','[]','[1]','['+','.join(['{}']*25)+']']:
            with self.assertRaises(ValueError):
                _pow.stringify_config(config)
        for elapsed in [-1,float('nan'),float('inf')]:
            with self.assertRaises(ValueError):
                solve('s','f',[0]*25,elapsed_ms=elapsed)
        self.assertFalse(_pow.verify('s','0','not-a-token'))


if __name__ == '__main__':
    unittest.main()
