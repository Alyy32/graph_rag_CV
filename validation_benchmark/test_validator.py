import json
import unittest
from pathlib import Path

from analyze_semantic_gap import evidence_gate


CASES = {
    case['id']: case
    for case in json.loads(
        (Path(__file__).with_name('cases.json')).read_text(encoding='utf-8-sig')
    )['cases']
}


def check(case_id):
    case = CASES[case_id]
    return evidence_gate({'text': case['passage']}, case, case['definition'])


class EvidenceGateTests(unittest.TestCase):
    def test_database_modelling_supports_schema_design(self):
        case = CASES['observed_database_2']
        self.assertTrue(evidence_gate(
            {'text': case['passage']},
            case,
            case['definition'],
        )[0])

    def test_database_modelling_does_not_establish_data_mining(self):
        self.assertFalse(check('observed_database_4')[0])

    def test_generic_ml_list_does_not_establish_visualisation(self):
        case = {
            'label_en': 'use visualisation software',
            'label_fr': 'utiliser des logiciels de visualisation',
        }
        self.assertEqual(evidence_gate(
            {'text': 'Machine Learning, NLP, statistiques'}, case,
        )[1], 'no_requirement_specific_anchor')

    def test_planned_work_is_not_completed_experience(self):
        self.assertEqual(check('synthetic_1_4')[1],
                         'planned_or_aspirational_evidence')

    def test_related_topics_are_not_equivalent_skills(self):
        self.assertFalse(check('synthetic_4_3')[0])

    def test_french_and_english_positive_evidence(self):
        self.assertTrue(check('synthetic_1_1')[0])
        self.assertTrue(check('synthetic_1_2')[0])

    def test_information_extraction_requires_extraction_from_documents(self):
        requirement = {
            'label_en': 'information extraction',
            'label_fr': "extraction de l'information",
        }
        definition = 'Extract information from unstructured or semi-structured digital documents.'
        self.assertTrue(evidence_gate({
            'text': "Extracted key fields from semi-structured PDF contracts."
        }, requirement, definition)[0])
        self.assertFalse(evidence_gate({
            'text': "Indexed a corpus of documents in ChromaDB."
        }, requirement, definition)[0])

    def test_data_processing_applications_require_processing_software(self):
        requirement = {
            'label_en': 'develop data processing applications',
            'label_fr': 'développer des applications de traitement des données',
        }
        definition = 'Create customised software for processing data.'
        self.assertTrue(evidence_gate({
            'text': 'Developed a Python application that transforms raw transactions.'
        }, requirement, definition)[0])
        self.assertFalse(evidence_gate({
            'text': 'Designed and developed a customer portal connected to an ERP.'
        }, requirement, definition)[0])

    def test_broad_data_labels_need_multiple_specific_anchors(self):
        passage = {
            'text': 'Modélisé la base de données et documenté les endpoints.'
        }
        for label in (
            'manage findable accessible interoperable and reusable data',
            'manage ICT data architecture',
            'integrate ICT data',
            'use spreadsheets software',
        ):
            self.assertFalse(evidence_gate(
                passage,
                {'label_en': label, 'label_fr': label},
                'Manage data in an ICT environment.',
            )[0], label)

    def test_structured_data_processing_and_mining_evidence(self):
        self.assertTrue(check('synthetic_3_1')[0])
        self.assertTrue(check('synthetic_3_2')[0])
        self.assertTrue(check('synthetic_4_1')[0])
        self.assertTrue(check('synthetic_4_2')[0])
        self.assertTrue(check('synthetic_5_1')[0])
        self.assertTrue(check('synthetic_5_2')[0])

    def test_structured_communication_evidence(self):
        self.assertTrue(check('synthetic_6_1')[0])
        self.assertTrue(check('synthetic_6_2')[0])

    def test_explicit_negation_is_not_evidence(self):
        self.assertEqual(check('synthetic_1_3')[1], 'explicit_negation')


if __name__ == '__main__':
    unittest.main()
