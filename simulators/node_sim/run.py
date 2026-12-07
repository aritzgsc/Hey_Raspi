"""Simulador de ESP32. Nunca se presenta como firmware ni hardware real."""
import argparse
import json
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"src"))
from heyraspi.gateway.mqtt import MQTTNode


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",type=Path,required=True)
    parser.add_argument("--latency",type=float,default=.01)
    parser.add_argument("--drop-ack",action="store_true")
    args=parser.parse_args()
    config=json.loads(args.config.read_text())
    node=MQTTNode(config["node_id"],config["host"],config["port"],config["password"],args.latency)
    node.drop_ack=args.drop_ack
    try:
        node.start()
        while True:time.sleep(1)
    except KeyboardInterrupt:pass
    finally:node.close()


if __name__=="__main__":main()
