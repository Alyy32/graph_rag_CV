"""Experimental bilingual retrieval + NLI evidence checking, run locally."""
import argparse
import os
import re
import unicodedata
from collections import Counter
from datetime import datetime, timezone

from bson import ObjectId
from neo4j import GraphDatabase
from pymongo import MongoClient

# Reuse the existing script's root .env loading, graph query and exact baseline.
from analyze_skill_gap import DATA_SCIENTIST, compare, fetch_requirements

EMBEDDING_MODEL = 'sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
NLI_MODEL = 'MoritzLaurer/mDeBERTa-v3-base-mnli-xnli'


def passages(text, size=85, overlap=20):
    """Heuristic PDF text segmentation; retain complete bullets and source offsets."""
    blocks, active, heading = [], None, ''

    def finish():
        nonlocal active
        if active:
            blocks.append(active)
            active = None

    offset = 0
    for raw in text.splitlines(keepends=True):
        line = raw.strip()
        start = offset + len(raw) - len(raw.lstrip())
        end = offset + len(raw.rstrip())
        offset += len(raw)
        if not line:
            finish()
            continue
        bullet = re.match(r"^(?:[•●▪]|[-–]\s)\s*", line)
        letters = ''.join(c for c in line if c.isalpha())
        section = bool(letters) and letters.isupper() and len(line) < 120
        # A year inside a narrative sentence is not a heading.
        date_at_end = re.search(
            r"\b(?:19|20)\d{2}(?:\s*[-–]\s*(?:present|présent|current|(?:19|20)\d{2}))?\s*\)?$",
            line, re.IGNORECASE,
        )
        title = (not bullet and len(line) <= 110 and not line.endswith('.')
                 and (date_at_end or line.casefold().endswith('projet personnel')))
        category = bool(re.match(r"^[^:]{2,65}\s*:", line)) and not bullet
        if section or title:
            finish()
            heading = line
            continue
        if bullet or category:
            finish()
        if bullet:
            start += bullet.end()
        if active is None:
            active = {'start': start, 'end': end, 'heading': heading}
        else:
            active['end'] = end
    finish()

    output = []
    for block in blocks:
        tokens = list(re.finditer(r"\S+", text[block['start']:block['end']]))
        for offset in range(0, len(tokens), size-overlap):
            subset = tokens[offset:offset+size]
            if len(subset) < 3:
                continue
            start = block['start'] + subset[0].start()
            end = block['start'] + subset[-1].end()
            body = text[start:end]
            output.append({'start': start, 'end': end, 'text': body,
                           'heading': block['heading'],
                           'retrieval_text': block['heading'] + '\n' + body})
            if offset+size >= len(tokens):
                break
    if not output:
        raise ValueError('Not enough CV text for semantic analysis.')
    return output


def folded(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.casefold())
                   if not unicodedata.combining(c))


GENERIC_EVIDENCE_TERMS = {
    'apply', 'create', 'data', 'demonstrate', 'develop', 'establish',
    'information', 'knowledge', 'process', 'skill', 'technique', 'use',
    'utiliser', 'donnees', 'donnee', 'information', 'competence',
    'technique', 'processus', 'developper', 'creer',
}
ANCHOR_STOPWORDS = {
    'a', 'an', 'and', 'avec', 'by', 'de', 'des', 'du', 'for', 'in', 'la',
    'le', 'les', 'of', 'pour', 'the', 'to', 'un', 'une', 'using', 'with',
}


def has_requirement_anchor(text, requirement, definition=''):
    """Require lexical corroboration before an NLI score can suggest support."""
    evidence_tokens = re.findall(r'[a-z]{3,}', folded(text))
    evidence_terms = set(evidence_tokens)
    target_text = ' '.join([
        requirement.get('label_en') or '',
        requirement.get('label_fr') or '',
        definition,
    ])
    target_terms = {
        term for term in re.findall(r'[a-z]{4,}', folded(target_text))
        if term not in GENERIC_EVIDENCE_TERMS
    }
    def content_bigrams(value):
        tokens = [
            token for token in re.findall(r'[a-z]{3,}', folded(value))
            if token not in ANCHOR_STOPWORDS
        ]
        return set(zip(tokens, tokens[1:]))

    target_bigrams = content_bigrams(target_text)
    evidence_bigrams = content_bigrams(text)
    if target_bigrams & evidence_bigrams:
        return True

    # A translated multi-word concept may share a meaningful content word
    # with a French label while the NLI model supplies the semantic link.
    # Prefix matching covers inflections (database/databases, model/modelled)
    # without claiming that semantically related topics are equivalent.
    return any(
        len(term) >= 5 and any(
            evidence.startswith(term[:max(5, len(term) - 2)])
            or term.startswith(evidence[:max(5, len(evidence) - 2)])
            for evidence in evidence_terms
        )
        for term in target_terms
    )


def requirement_shape(text, requirement, definition=''):
    """Check that evidence contains the requirement's action and object."""
    corpus = folded(' '.join([
        requirement.get('label_en') or '',
        requirement.get('label_fr') or '',
        definition,
    ]))
    evidence = folded(text)

    def contains(terms):
        return any(re.search(r'\b' + re.escape(term) + r'\w*\b', evidence)
                   for term in terms)

    if ('use databases' in corpus or 'utiliser des bases de donnees' in corpus):
        if (contains(('use', 'used', 'utilise', 'query', 'interroger',
                      'update', 'modifier', 'sql', 'postgres', 'mysql'))
                and contains(('database', 'base', 'table', 'record', 'commande',
                              'client', 'sql', 'postgres', 'mysql'))):
            return True, 'database_usage_action'
        # Fall through to the generic anchor/action checks for evidence such
        # as database modelling, which is still valid evidence of database use.
    if 'information extraction' in corpus or 'extraction de l' in corpus:
        return (
            contains(('extract', 'extrait', 'extraire', 'elic', 'retrieve', 'parse'))
            and contains(('document', 'pdf', 'source', 'field', 'information',
                           'champ', 'contrat'))
        ), 'extraction_action_and_source'
    if ('data processing applications' in corpus
            or 'applications de traitement' in corpus):
        return (
            contains(('develop', 'developpe', 'concu', 'construi', 'built',
                      'implemented', 'created'))
            and contains(('application', 'software', 'logiciel', 'pipeline',
                          'portail'))
            and contains(('process', 'transform', 'aggregate', 'trait', 'calcule',
                          'indicateur', 'transaction'))
        ), 'software_and_processing_action'
    if ('data processing techniques' in corpus
            or 'techniques de traitement' in corpus):
        return (
            contains(('collect', 'collected', 'collecte', 'gather', 'gathered',
                      'clean', 'cleaned', 'nettoye', 'nettoy', 'process',
                      'processed', 'traite', 'trait', 'transform', 'transformed',
                      'transforme', 'aggregate', 'aggregated', 'aggrege',
                      'update', 'updated', 'mis a jour', 'chart', 'graph',
                      'graphique', 'statistic', 'statistique'))
            and contains(('data', 'donnee', 'vente', 'sales', 'transaction',
                          'table', 'figure', 'chart', 'graph', 'indicateur')),
            'data_manipulation_action',
        )
    if ('data mining' in corpus or 'extraction de donnees' in corpus):
        return (
            contains(('mine', 'mining', 'mining', 'extract', 'extrait',
                      'extraire', 'analys', 'clustering', 'cluster',
                      'pattern', 'profil', 'tendance', 'trend'))
            and contains(('dataset', 'data', 'donnee', 'transaction',
                          'customer', 'client', 'pattern', 'profil',
                          'tendance', 'trend', 'million')),
            'pattern_discovery_action',
        )
    if ('communicate with a non-scientific audience' in corpus
            or 'communiquer des resultats scientifiques' in corpus):
        return (
            contains(('communicat', 'present', 'presente', 'explique',
                      'explain', 'vulgar', 'illustr', 'visual', 'audience',
                      'public', 'general', 'accessible', 'simple'))
            and contains(('scientific', 'scientifique', 'study', 'etude',
                          'finding', 'resultat', 'research', 'recherche',
                          'public', 'audience')),
            'audience_communication_action',
        )
    if ('data processes' in corpus or 'traitements de donnees' in corpus):
        return (
            contains(('develop', 'developpe', 'implement', 'implemente',
                      'pipeline', 'traitement', 'process', 'transform',
                      'calcule', 'calcul', 'indicator', 'indicateur'))
            and contains(('data', 'donnee', 'transaction', 'revenue',
                          'revenu', 'indicator', 'indicateur', 'python',
                          'pipeline')),
            'data_process_action',
        )
    if ('data models' in corpus or 'modeles de donnees' in corpus
            or 'database scheme' in corpus or 'schema de base' in corpus):
        return (
            contains(('model', 'modelise', 'design', 'designed', 'schema',
                      'schéma', 'concu', 'conception'))
            and contains(('database', 'base', 'donnee', 'data', 'table',
                          'column', 'relation', 'relationship', 'entity',
                          'entite', 'conceptual', 'conceptuel', 'logical',
                          'logique', 'schema', 'schéma'))
        ), 'modelling_and_data_structure'
    return True, 'general_requirement_shape'


def broad_requirement_guard(text, requirement):
    """Reject broad labels supported only by one generic definition word."""
    labels = ' '.join([
        requirement.get('label_en') or '',
        requirement.get('label_fr') or '',
    ])
    label_words = [
        word for word in re.findall(r'[a-z]{4,}', folded(labels))
        if word not in GENERIC_EVIDENCE_TERMS and word not in ANCHOR_STOPWORDS
    ]
    if len(label_words) < 3:
        return True
    evidence = folded(text)
    matched = sum(
        any(re.search(r'\b' + re.escape(word[:max(5, len(word) - 2)]) + r'\w*\b',
                      evidence) for _ in (0,))
        for word in set(label_words)
    )
    return matched >= 2


def short_claim(requirement):
    label = (requirement.get('label_en') or '').strip().rstrip('.')
    action = re.match(
        r'^(apply|build|collect|communicate|conduct|create|define|deliver|demonstrate|'
        r'design|develop|disseminate|draft|establish|evaluate|execute|handle|implement|'
        r'increase|integrate|interact|interpret|manage|mentor|normalise|normalize|'
        r'operate|perform|promote|publish|query|report|speak|synthesise|teach|think|use|write)\b',
        label, re.IGNORECASE,
    )
    if action:
        return 'The candidate knows how to ' + label + '.'
    if label:
        return 'The candidate has knowledge of ' + label + '.'
    return 'Cette personne possède la compétence suivante : ' + requirement['label_fr'] + '.'


def evidence_gate(item, requirement, definition=''):
    text = folded(item['text'])
    if re.search(r'\b(without|sans|not|no|ne\s+pas|pas\s+de)\b', text):
        return False, 'explicit_negation'
    # Explicit labels are evidence of a declared skill, not a proficiency level.
    explicit = any(
        re.search(r'(?<!\w)' + re.escape(folded(requirement.get(key) or '')) + r'(?!\w)', text)
        for key in ('label_en', 'label_fr') if requirement.get(key)
    )
    intention = re.search(
        r'\b(objectif|souhaite|en cours|recherche un stage|a la recherche|'
        r'plan to|planning to|intend to|aim to|in progress|seeking)\b', text,
    )
    if intention:
        return False, 'planned_or_aspirational_evidence'
    shape_ok, shape_reason = requirement_shape(text, requirement, definition)
    if not shape_ok:
        return False, 'missing_' + shape_reason
    # Definitions can describe a French skill using English wording. For
    # specialised requirements, the action/object shape is stronger evidence
    # than requiring a translated label token.
    specialised_shape = shape_reason != 'general_requirement_shape'
    if not specialised_shape and not has_requirement_anchor(text, requirement, definition):
        return False, 'no_requirement_specific_anchor'
    if shape_reason == 'general_requirement_shape' and not broad_requirement_guard(
            text, requirement):
        return False, 'broad_requirement_needs_multiple_anchors'
    action = re.search(
        r'\b(concu|developpe|modelise|implemente|realise|deploye|constitue|indexe|'
        r'optimise|teste|evalue|cree|automatise|analyse|nettoye|normalise|utilise|'
        r'collecte|traite|aggrege|presente|explique|extrait|'
        r'mis en place|designed|developed|modelled|modeled|implemented|built|'
        r'deployed|indexed|optimized|tested|evaluated|created|automated|analysed|'
        r'analyzed|cleaned|normalized|normalised|used|collected|processed|extracted|'
        r'aggregated|presented|explained|transformed)\b', text,
    )
    if explicit:
        return True, 'explicit_skill_declaration'
    if action:
        return True, 'concrete_action_requires_semantic_check'
    return False, 'insufficient_specific_evidence'


def structured_evidence_score(item, requirement, definition=''):
    """Score only observable CV facts; NLI remains a secondary consistency check."""
    eligible, reason = evidence_gate(item, requirement, definition)
    if not eligible:
        return 0.0
    if reason == 'explicit_skill_declaration':
        return 0.9
    if reason.endswith('_action') or reason == 'concrete_action_requires_semantic_check':
        return 0.95
    return 0.8


def decision_for(review, evidence, threshold, definition_available=True):
    if review == 'accepted':
        return 'reviewed_supported'
    if review == 'rejected':
        return 'reviewed_rejected'
    if review == 'uncertain':
        return 'uncertain'
    if not evidence:
        return 'no_evidence_found'
    # Inspect all passages: a high-scoring weak passage must not hide a stronger one.
    eligible = [e for e in evidence if e.get('eligible', False)]
    if any(
        (
            e['entailment'] >= threshold and e['contradiction'] <= 0.1
        )
        or (
            e.get('structured_score', 0.0) >= 0.95
            and e['contradiction'] <= 0.2
        )
        for e in eligible
    ):
        return 'model_suggested'
    if any(e['entailment'] >= 0.5 for e in evidence):
        return 'uncertain'
    return 'no_evidence_found'


def describe_requirements(requirements):
    query = '''MATCH (s:ESCO:Skill) WHERE s.uri IN $uris
    RETURN s.uri AS uri, s.description_en AS description_en,
           s.description_fr AS description_fr'''
    with GraphDatabase.driver(os.environ['NEO4J_URI'], auth=(
        os.environ['NEO4J_USERNAME'], os.environ['NEO4J_PASSWORD']
    )) as driver:
        with driver.session(database=os.getenv('NEO4J_DATABASE', 'neo4j')) as session:
            return {r['uri']: dict(r) for r in session.run(query, uris=[r['uri'] for r in requirements])}


def query_variants(requirement, description):
    variants = []
    for language in ('en', 'fr'):
        label = (requirement.get(f'label_{language}') or '').strip()
        definition = (description.get(f'description_{language}') or '').strip()
        if label:
            variants.append({'source': f'label_{language}', 'text': label})
        if definition:
            # Short separate definition windows avoid burying the label or
            # silently losing most of a long definition to encoder truncation.
            tokens = definition.split()
            for start in range(0, len(tokens), 45):
                variants.append({'source': f'description_{language}_{start}',
                                 'text': ' '.join(tokens[start:start+60])})
                if start+60 >= len(tokens):
                    break
    if not variants:
        raise ValueError('Requirement has neither labels nor definitions.')
    return variants


def rank_scores(scores, evidence, variants, top_k):
    # Each column is one independent query; keep its strongest retrieval hit.
    ranked = []
    for item, row in zip(evidence, scores):
        best = max(range(len(row)), key=lambda column: row[column])
        ranked.append(dict(item, retrieval_similarity=float(row[best]),
                           retrieval_query=variants[best]['text'],
                           retrieval_query_source=variants[best]['source']))
    return sorted(ranked, key=lambda item: item['retrieval_similarity'], reverse=True)[:top_k]


def retrieve(requirements, descriptions, evidence, top_k, device):
    from sentence_transformers import SentenceTransformer
    encoder = SentenceTransformer(EMBEDDING_MODEL, device=device)
    groups = [query_variants(r, descriptions.get(r['uri'], {})) for r in requirements]
    queries = [variant['text'] for group in groups for variant in group]
    # Rank on the evidence body; preserve headings as context metadata.
    # This prevents a job title from overwhelming a specific achievement.
    vectors = encoder.encode([e['text'] for e in evidence], normalize_embeddings=True,
                             convert_to_numpy=True, show_progress_bar=True)
    query_vectors = encoder.encode(queries, normalize_embeddings=True,
                                   convert_to_numpy=True, show_progress_bar=False)
    rankings, offset = [], 0
    for variants in groups:
        scores = vectors @ query_vectors[offset:offset+len(variants)].T
        rankings.append(rank_scores(scores.tolist(), evidence, variants, top_k))
        offset += len(variants)
    return encoder, rankings


def inspect_retrieval(requirements, descriptions, evidence, top_k, device):
    targets = {'design database scheme', 'use databases',
               'communicate with a non-scientific audience'}
    selected = [r for r in requirements if (r.get('label_en') or '').casefold() in targets]
    if not selected:
        selected = requirements[:3]
    _, rankings = retrieve(selected, descriptions, evidence, top_k, device)
    for requirement, items in zip(selected, rankings):
        print('\nREQUIREMENT:', requirement['label_en'])
        for rank, item in enumerate(items, 1):
            print(f"\n  Candidate {rank} (similarity, not confidence: {item['retrieval_similarity']:.3f})")
            print('  BEST QUERY:', item.get('retrieval_query_source'), '|', item.get('retrieval_query'))
            print('  HEADING:', item.get('heading', ''))
            print('  PASSAGE:', item['text'])
    print('\nRetrieval diagnostic only. No NLI classification or MongoDB updates.')


def infer(requirements, descriptions, evidence, reviews, threshold, top_k, device):
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    print('Loading local models (first use downloads model weights)...', flush=True)
    encoder, rankings = retrieve(requirements, descriptions, evidence, top_k, device)
    tokenizer = AutoTokenizer.from_pretrained(NLI_MODEL)
    model = AutoModelForSequenceClassification.from_pretrained(NLI_MODEL).to(device).eval()
    labels = {str(v).lower(): int(k) for k, v in model.config.id2label.items()}
    if not {'entailment', 'neutral', 'contradiction'}.issubset(labels):
        raise ValueError(f'Unexpected NLI label mapping: {labels}')

    results = []
    for number, (requirement, selected) in enumerate(zip(requirements, rankings), 1):
        description = descriptions.get(requirement['uri'], {})
        definition = (description.get('description_en') or description.get('description_fr') or '').strip()
        hypothesis = short_claim(requirement)
        # ESCO definitions remain retrieval context and audit metadata, not
        # a conjunction of claims that one CV passage must prove in full.
        definition_truncated = False
        batch = tokenizer([e['text'] for e in selected], [hypothesis]*len(selected),
                          padding=True, truncation='only_first', max_length=512, return_tensors='pt')
        batch = {key: value.to(device) for key, value in batch.items()}
        with torch.inference_mode():
            probabilities = torch.softmax(model(**batch).logits, dim=-1).cpu().tolist()
        for item, scores in zip(selected, probabilities):
            for label in ('entailment', 'neutral', 'contradiction'):
                item[label] = float(scores[labels[label]])
        for item in selected:
            item['eligible'], item['evidence_reason'] = evidence_gate(
                item, requirement, definition
            )
            item['structured_score'] = structured_evidence_score(
                item, requirement, definition
            )
        selected.sort(key=lambda e: (e['eligible'], e['entailment']), reverse=True)
        status = decision_for(reviews.get(requirement['uri']), selected, threshold, bool(definition) and not definition_truncated)
        results.append({**requirement, 'decision': status, 'evidence': selected,
                        'hypothesis': hypothesis, 'esco_definition': definition,
                        'definition_truncated': definition_truncated})
        print(f"[{number}/{len(requirements)}] {status}: {requirement['label_en']}", flush=True)
    return results, {
        'embedding_model': EMBEDDING_MODEL, 'nli_model': NLI_MODEL,
        'embedding_revision': getattr(encoder[0].auto_model.config, '_commit_hash', None),
        'nli_revision': getattr(model.config, '_commit_hash', None),
        'entailment_threshold': threshold, 'top_k': top_k,
        'threshold_calibrated': False,
        'validation_method': 'short_claim_with_structured_evidence_and_nli_secondary_v4',
        'retrieval_method': 'separate_bilingual_queries_max_similarity_v1',
    }


def summarize(results):
    summary = {}
    for importance in ('essential', 'optional'):
        rows = [r for r in results if r['importance'] == importance]
        counts = Counter(r['decision'] for r in rows)
        total = len(rows)
        supported = counts['reviewed_supported']
        summary[importance] = {'total': total, 'counts': dict(counts),
            'reviewed_coverage_percent': round(100*supported/total, 1) if total else None,
            'ai_suggestions': counts['model_suggested']}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cv_id')
    parser.add_argument('--owner', required=True)
    parser.add_argument('--occupation-uri', default=DATA_SCIENTIST)
    parser.add_argument('--threshold', type=float, default=0.65)
    parser.add_argument('--top-k', type=int, default=3)
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    parser.add_argument('--retrieval-only', action='store_true', help='Inspect evidence retrieval without NLI or database writes.')
    args = parser.parse_args()
    print('VALIDATOR v6: short skill claims + requirement anchors', flush=True)
    if not ObjectId.is_valid(args.cv_id):
        parser.error('Invalid CV ID.')
    if not 0.5 < args.threshold <= 1 or not 1 <= args.top_k <= 10:
        parser.error('Threshold must be > 0.5 and <= 1; top-k must be 1..10.')
    required = ('MONGODB_URI','MONGODB_DATABASE','NEO4J_URI','NEO4J_USERNAME','NEO4J_PASSWORD')
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        parser.error('Missing .env settings: ' + ', '.join(missing))
    identity = {'_id': ObjectId(args.cv_id), 'owner_id': args.owner}
    with MongoClient(os.environ['MONGODB_URI'], serverSelectionTimeoutMS=5000, tz_aware=True) as client:
        cvs = client[os.environ['MONGODB_DATABASE']]['cvs']
        cv = cvs.find_one(identity)
        if not cv or cv.get('status') != 'extracted':
            raise ValueError('CV absent or not ready.')
        expiry = cv.get('expires_at')
        if expiry and expiry <= datetime.now(timezone.utc):
            raise ValueError('CV expired.')
        text = cv.get('text')
        if not isinstance(text, str) or not text.strip():
            raise ValueError('CV text is empty.')
        analysis = cv.get('analysis', {})
        reviews = analysis.get('manual_review', [])
        if not isinstance(reviews, list):
            raise ValueError('Invalid manual review format.')
        occupation, raw = fetch_requirements(args.occupation_uri)
        baseline = compare(raw, reviews)  # Also validates reviews and relationships.
        unique = {}
        for row in raw:
            if row['uri'] not in unique or row['importance'] == 'essential':
                unique[row['uri']] = {k: row.get(k) for k in ('uri','label_en','label_fr','importance')}
        requirements = list(unique.values())
        descriptions = describe_requirements(requirements)
        evidence = passages(text)
        if args.retrieval_only:
            inspect_retrieval(requirements, descriptions, evidence, args.top_k, args.device)
            return
        results, config = infer(requirements, descriptions, evidence,
            {r['uri']: r['decision'] for r in reviews}, args.threshold, args.top_k, args.device)
        summary = summarize(results)
        if expiry and expiry <= datetime.now(timezone.utc):
            raise ValueError('CV expired during processing.')
        saved = cvs.update_one({**identity, 'status': 'extracted', 'text': text, 'expires_at': expiry,
            'analysis.manual_review': reviews if 'manual_review' in analysis else {'$exists': False}},
            {'$set': {'analysis.semantic_skill_gap': {
                'version': 6, 'occupation': occupation, 'generated_at': datetime.now(timezone.utc),
                'config': config, 'review_snapshot': reviews, 'exact_baseline': baseline,
                'requirements': results, 'summary': summary,
                'note': 'Only manually reviewed support counts toward coverage. AI suggestions are unvalidated; NLI scores are uncalibrated.',
            }}})
        if saved.matched_count != 1:
            raise RuntimeError('CV or reviews changed. Rerun.')
    for importance, group in summary.items():
        print(f"\n{importance.upper()}: exact baseline {baseline[importance]['coverage_percent']}%")
        print(f"Reviewed coverage: {group['reviewed_coverage_percent']}%")
        print(f"AI suggestions (excluded from coverage): {group['ai_suggestions']}")
        print(group['counts'])
    print('\nSaved: analysis.semantic_skill_gap. Exact baseline and manual reviews preserved.')
    print('AI suggestions are not confirmed skills or recommendation inputs.')
    print('\nFirst five AI suggestions for development evaluation:')
    suggestions = [r for r in results if r['decision'] == 'model_suggested']
    for item in suggestions[:5]:
        best = max((e for e in item['evidence'] if e.get('eligible')), key=lambda e: e['entailment'])
        print('\nSKILL:', item['label_en'])
        print('ESCO DEFINITION:', item['esco_definition'])
        print('CV PASSAGE:', best['text'])
        print('UNVALIDATED MODEL SCORE:', round(best['entailment'], 3))


if __name__ == '__main__':
    main()
