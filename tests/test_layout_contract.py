import json,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'integrations'))
from build_local_flow import build
def test_generated_node_red_flow_matches_central_layout():
    assert json.loads((ROOT/'integrations/node-red-v2-local.json').read_text(encoding='utf-8'))==build()
