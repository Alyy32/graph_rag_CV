"""Frozen v5 pure decision functions for reproducible development comparisons."""
import re
import unicodedata

def folded(text):
    return ''.join(c for c in unicodedata.normalize('NFKD', text.casefold())
                   if not unicodedata.combining(c))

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

def evidence_gate(item, requirement):
    text = folded(item['text'])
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
    action = re.search(
        r'\b(concu|developpe|modelise|implemente|realise|deploye|constitue|indexe|'
        r'optimise|teste|evalue|cree|automatise|analyse|nettoye|normalise|utilise|'
        r'mis en place|designed|developed|modelled|modeled|implemented|built|'
        r'deployed|indexed|optimized|tested|evaluated|created|automated|analysed|'
        r'analyzed|cleaned|normalized|normalised|used)\b', text,
    )
    if explicit:
        return True, 'explicit_skill_declaration'
    if action:
        return True, 'concrete_action_requires_semantic_check'
    return False, 'insufficient_specific_evidence'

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
    if any(e['entailment'] >= threshold and e['contradiction'] <= 0.1 for e in eligible):
        return 'model_suggested'
    if any(e['entailment'] >= 0.5 for e in evidence):
        return 'uncertain'
    return 'no_evidence_found'
