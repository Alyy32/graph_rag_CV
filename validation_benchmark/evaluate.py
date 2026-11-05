"""Read-only development evaluation. No MongoDB/Neo4j access or CV updates."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analyze_semantic_gap import (
    decision_for as v6_decision_for,
    evidence_gate as v6_evidence_gate,
    short_claim as v6_short_claim,
    structured_evidence_score as v6_structured_evidence_score,
)
from validator_v5_snapshot import (
    decision_for as v5_decision_for,
    evidence_gate as v5_evidence_gate,
    short_claim as v5_short_claim,
)

DEFAULT_MODEL = 'MoritzLaurer/mDeBERTa-v3-base-mnli-xnli'


def metrics(rows):
    tp = sum(r['expected'] == 'supported' and r['predicted'] == 'model_suggested' for r in rows)
    fp = sum(r['expected'] == 'insufficient' and r['predicted'] == 'model_suggested' for r in rows)
    fn = sum(r['expected'] == 'supported' and r['predicted'] != 'model_suggested' for r in rows)
    tn = len(rows)-tp-fp-fn
    return {'cases': len(rows), 'tp': tp, 'fp': fp, 'fn': fn, 'tn': tn,
            'precision': tp/(tp+fp) if tp+fp else None,
            'recall': tp/(tp+fn) if tp+fn else None,
            'f1': 2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else None,
            'uncertain': sum(r['predicted'] == 'uncertain' for r in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--device', choices=('cpu','cuda'), default='cpu')
    parser.add_argument('--threshold', type=float, default=.65)
    parser.add_argument('--batch-size', type=int, default=4)
    parser.add_argument('--model', default=DEFAULT_MODEL,
                        help='Local/Hugging Face sequence-classification model.')
    parser.add_argument('--output', type=Path, help='Optional local JSON report; none written by default.')
    args = parser.parse_args()
    if not .5 < args.threshold <= 1 or args.batch_size < 1:
        parser.error('Threshold must be > .5 and <= 1; batch size must be positive.')
    import torch
    from transformers import AutoTokenizer, AutoModelForSequenceClassification
    if args.device == 'cuda' and not torch.cuda.is_available():
        parser.error('CUDA is unavailable in this Python environment.')
    payload = json.loads(Path(__file__).with_name('cases.json').read_text(encoding='utf-8'))
    cases = payload['cases']
    if len({c['id'] for c in cases}) != len(cases):
        raise ValueError('Duplicate case identifiers.')
    print('DEVELOPMENT BENCHMARK: assistant-drafted references, not a validated test set.', flush=True)
    print('Observed and synthetic examples will be reported separately.', flush=True)
    print(f'MODEL: {args.model}', flush=True)
    tokenizer = AutoTokenizer.from_pretrained(args.model)
    model = AutoModelForSequenceClassification.from_pretrained(args.model).to(args.device).eval()
    labels = {str(v).lower():int(k) for k,v in model.config.id2label.items()}
    if not {'entailment','neutral','contradiction'} <= labels.keys():
        raise ValueError(f'Unexpected model labels: {labels}')
    tasks=[]
    methods = {
        'v5': (v5_short_claim, v5_evidence_gate, v5_decision_for),
        'v6': (v6_short_claim, v6_evidence_gate, v6_decision_for),
    }
    for method in ('v5', 'v6'):
        for case in cases:
            hypothesis = methods[method][0](case)
            tasks.append((method,case,hypothesis))
    results=[]
    for start in range(0,len(tasks),args.batch_size):
        batch_tasks=tasks[start:start+args.batch_size]
        batch=tokenizer([c['passage'] for _,c,_ in batch_tasks],[h for _,_,h in batch_tasks],
                        padding=True,truncation='only_first',max_length=512,return_tensors='pt')
        batch={k:v.to(args.device) for k,v in batch.items()}
        with torch.inference_mode():
            probabilities=torch.softmax(model(**batch).logits,dim=-1).cpu().tolist()
        for (method,case,hypothesis),scores in zip(batch_tasks,probabilities):
            evidence={'text':case['passage'],**{k:float(scores[v]) for k,v in labels.items()}}
            gate, decide = methods[method][1:]
            if method == 'v6':
                evidence['eligible'], reason = gate(
                    evidence, case, case['definition']
                )
                evidence['structured_score'] = v6_structured_evidence_score(
                    evidence, case, case['definition']
                )
            else:
                evidence['eligible'], reason = gate(evidence, case)
            predicted=decide(None,[evidence],args.threshold)
            results.append({**case,'method':method,'hypothesis':hypothesis,
                            'predicted':predicted,'gate_reason':reason,'scores':evidence})
        print(f'Checked {min(start+args.batch_size,len(tasks))}/{len(tasks)} pairs',flush=True)
    for method in ('v5', 'v6'):
        print('\nMETHOD:',method)
        for origin in ('observed_cv','synthetic'):
            subset=[r for r in results if r['method']==method and r['origin']==origin]
            score=metrics(subset)
            def percent(value):return 'N/A' if value is None else f'{100*value:.1f}%'
            print(f"  {origin}: n={score['cases']}; precision={percent(score['precision'])}; recall={percent(score['recall'])}; F1={percent(score['f1'])}")
            print(f"    False accepts={score['fp']}; missed supported={score['fn']}; uncertain={score['uncertain']}")
        errors=[r for r in results if r['method']==method and
                ((r['predicted']=='model_suggested') != (r['expected']=='supported'))]
        print('  First five errors:')
        for item in errors[:5]:
            print(f"    {item['id']} | {item['label_en']} | expected={item['expected']} | predicted={item['predicted']}")
    if args.output:
        if args.output.exists():
            raise FileExistsError('Choose a new report filename; existing reports are preserved.')
        args.output.write_text(json.dumps({'model':args.model,'model_revision':getattr(model.config,'_commit_hash',None),
            'threshold':args.threshold,'device':args.device,'reference_status':'assistant_draft',
            'results':results},ensure_ascii=False,indent=2),encoding='utf-8')
        print('Report:',args.output)
    print('\nNo databases were read or changed. No winner can be generalized from this development set.')


if __name__=='__main__':
    main()
