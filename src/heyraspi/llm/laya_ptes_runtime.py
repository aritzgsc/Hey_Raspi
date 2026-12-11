"""Lightweight choice-only Laya PT/ES runtime, matching laya 0.3.11.
Sequence and temperature logic follows laya/common.py and agent.py (v0.3.11).
Requires numpy, tokenizers and onnxruntime; no torch on the Raspberry Pi.
"""
import json
import math
from pathlib import Path


def encode(tok, cfg, text, question, options):
    # Native checkpoint protocol includes the key before the description.
    def tokens(value):
        return tok.encode(value.replace(cfg['mask_token'], ' '), add_special_tokens=False).ids
    head = tokens('choice question: ' + question)
    opts = [[cfg['mask_id']] + tokens(' ' + k + (': ' + v if v else ''))[:48]
            for k, v in options.items()]
    budget = cfg['head_max_len'] - sum(map(len, opts))
    if budget < 16:
        per = max(4, (cfg['head_max_len'] - 16) // max(1, len(opts)))
        opts = [o[:per] for o in opts]
        budget = cfg['head_max_len'] - sum(map(len, opts))
    ids = [cfg['cls_id']] + head[:max(8, budget)] + [cfg['sep_id']]
    markers = []
    for o in opts:
        markers.append(len(ids)); ids.extend(o)
    ids.append(cfg['sep_id'])
    st = tokens(text)
    room = max(0, cfg['max_len'] - len(ids) - 1)
    if len(st) > room:
        raise ValueError('PT/ES: context exceeds checkpoint budget; refusing truncation')
    ids.extend(st); ids.append(cfg['sep_id'])
    if len(ids) > cfg['max_len'] or len(set(markers)) != len(options):
        raise ValueError('PT/ES: invalid sequence')
    return ids, markers


def feeds(ids, markers):
    import numpy as np
    t = np.asarray([ids], dtype=np.int64)
    m = np.asarray([markers], dtype=np.int64)
    return {'input_ids': t, 'attention_mask': np.ones_like(t), 'marker_pos': m,
            'marker_mask': np.ones_like(m, dtype=np.bool_), 'qtype': np.zeros(1, dtype=np.int64)}


def probs(logits, cfg, count):
    import numpy as np
    size = '2' if count <= 2 else '3-5' if count <= 5 else '6-10' if count <= 10 else '11+'
    raw = cfg['temperature_by_options'].get('choice:'+size, cfg['temperature'][0])
    try:
        t = float(raw)
        t = min(5.0, max(0.5, t)) if math.isfinite(t) else 1.0
    except (ValueError, TypeError):
        t = 1.0
    z = np.asarray(logits, dtype=np.float64).reshape(-1) / t
    if len(z) != count or not np.isfinite(z).all():
        raise ValueError('PT/ES: invalid logits')
    w = np.exp(z-z.max())
    return w/w.sum()


def predictor(folder, threads=4):
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer
    folder = Path(folder)
    cfg = json.loads((folder/'runtime.json').read_text(encoding='utf-8'))
    if cfg.get('protocol') != 'laya-0.3.11-choice' or not cfg.get('verified'):
        raise ValueError('PT/ES: missing verified export metadata')
    if cfg['graph'] not in ('model.onnx', 'model_fp16.onnx'):
        raise ValueError('PT/ES: invalid graph name')
    tok = Tokenizer.from_file(str(folder/'tokenizer.json'))
    o = ort.SessionOptions(); o.intra_op_num_threads = int(threads); o.inter_op_num_threads = 1
    session = ort.InferenceSession(str(folder/cfg['graph']), o, providers=['CPUExecutionProvider'])
    if {x.name for x in session.get_inputs()} != {'input_ids','attention_mask','marker_pos','marker_mask','qtype'}:
        raise ValueError('PT/ES: unexpected input signature')
    # Check actual ARM64 execution against laptop reference before serving.
    for row in cfg['fixtures']:
        ids, markers = encode(tok, cfg, row['state'], row['question'], row['options'])
        if ids != row['ids'] or markers != row['markers']:
            raise ValueError('PT/ES: tokenizer parity failed')
        p = probs(session.run(['logits'], feeds(ids, markers))[0], cfg, len(markers))
        if int(np.argmax(p)) != row['top1'] or float(np.max(np.abs(p-row['probs']))) > cfg['prob_tolerance']:
            raise ValueError('PT/ES: inference parity failed; do not score this model')
    print('PT/ES: tokenizer and inference parity passed; graph:',cfg['graph'],flush=True)
    def predict(state, questions):
        answers = {}
        for name,q in questions.items():
            if q['type'] != 'choice':
                raise ValueError('PT/ES lab supports choice only')
            options = q['criteria']
            ids, markers = encode(tok, cfg, state, q['instructions'], options)
            p = probs(session.run(['logits'], feeds(ids, markers))[0], cfg, len(markers))
            keys = list(options)
            answers[name] = {'type':'choice','choice':keys[int(np.argmax(p))], 'probabilities':dict(zip(keys,map(float,p)))}
        return {'answers':answers}
    return predict
