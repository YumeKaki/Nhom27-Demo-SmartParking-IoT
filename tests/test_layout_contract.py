import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]

def test_public_test_node_red_flow_uses_contract_namespace():
    flow=json.loads((ROOT/'integrations/node-red-v2-public-test.json').read_text(encoding='utf-8'))
    telemetry=next(n for n in flow if n.get('type')=='mqtt in' and n.get('name')=='Device telemetry')
    assert telemetry['topic']=='smartparking/public-test/spiot3d-7e39c1/v2/ESP32-SIM-01/telemetry'
    assert telemetry['qos']=='1'
