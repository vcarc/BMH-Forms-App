"""
Unit tests for ComparisonService.
Tests insight calculation (form4 subscales, form2/form3 total-only) and empty insights structure.
"""

import pytest
from unittest.mock import Mock, patch
from app.services.comparison_service import ComparisonService


class TestComparisonService:
    """Test cases for ComparisonService."""

    def setup_method(self):
        """Set up test fixtures."""
        self.service = ComparisonService()

    def test_empty_insights_structure(self):
        """Test that _empty_insights returns the expected structure."""
        result = self.service._empty_insights()
        assert result == {
            'overall_trend': 'stable',
            'improvements': [],
            'declines': [],
            'stable': [],
        }

    def test_calculate_insights_fewer_than_two_forms(self):
        """Test that fewer than 2 forms returns empty insights."""
        one_form = [{'id': 1, 'score_data': {'total_score': 10}}]
        assert self.service.calculate_insights(one_form, 'form2') == self.service._empty_insights()
        assert self.service.calculate_insights([], 'form1') == self.service._empty_insights()

    def test_calculate_insights_unknown_form_returns_empty(self):
        """Test that unknown form_name returns empty insights."""
        two_forms = [
            {'score_data': {'total_score': 5}},
            {'score_data': {'total_score': 10}},
        ]
        result = self.service.calculate_insights(two_forms, 'unknown_form')
        assert result == self.service._empty_insights()

    # --- Form1 (readiness_score) insights: higher is better, threshold 0.5 ---

    def test_calculate_insights_form1_improving(self):
        """Form1: readiness_score increases (higher is better) → improving."""
        forms = [
            {'score_data': {'readiness_score': 8.0}},
            {'score_data': {'readiness_score': 9.0}},
        ]
        result = self.service.calculate_insights(forms, 'form1')
        assert result['overall_trend'] == 'improving'

    def test_calculate_insights_form1_declining(self):
        """Form1: readiness_score decreases → declining."""
        forms = [
            {'score_data': {'readiness_score': 10.0}},
            {'score_data': {'readiness_score': 9.0}},
        ]
        result = self.service.calculate_insights(forms, 'form1')
        assert result['overall_trend'] == 'declining'

    def test_calculate_insights_form1_stable(self):
        """Form1: readiness_score change within threshold (0.5) → stable."""
        forms = [
            {'score_data': {'readiness_score': 10.0}},
            {'score_data': {'readiness_score': 10.3}},
        ]
        result = self.service.calculate_insights(forms, 'form1')
        assert result['overall_trend'] == 'stable'

    # --- Form4 (DASS) insights: subscales, lower is better ---

    def test_calculate_form4_insights_improving(self):
        """Form4: more subscales improved than worsened → improving."""
        forms = [
            {
                'score_data': {
                    'subscales': {
                        'depression': {'score': 10},
                        'anxiety': {'score': 10},
                        'stress': {'score': 10},
                    }
                },
            },
            {
                'score_data': {
                    'subscales': {
                        'depression': {'score': 6},
                        'anxiety': {'score': 5},
                        'stress': {'score': 7},
                    }
                },
            },
        ]
        result = self.service.calculate_insights(forms, 'form4')
        assert result['overall_trend'] == 'improving'
        assert result['improvements'] == []
        assert result['declines'] == []
        assert result['stable'] == []

    def test_calculate_form4_insights_declining(self):
        """Form4: more subscales worsened than improved → declining."""
        forms = [
            {
                'score_data': {
                    'subscales': {
                        'depression': {'score': 4},
                        'anxiety': {'score': 5},
                        'stress': {'score': 4},
                    }
                },
            },
            {
                'score_data': {
                    'subscales': {
                        'depression': {'score': 10},
                        'anxiety': {'score': 10},
                        'stress': {'score': 10},
                    }
                },
            },
        ]
        result = self.service.calculate_insights(forms, 'form4')
        assert result['overall_trend'] == 'declining'
        assert result['improvements'] == []
        assert result['declines'] == []
        assert result['stable'] == []

    def test_calculate_form4_insights_stable(self):
        """Form4: balanced or small changes → stable."""
        forms = [
            {
                'score_data': {
                    'subscales': {
                        'depression': {'score': 8},
                        'anxiety': {'score': 8},
                        'stress': {'score': 8},
                    }
                },
            },
            {
                'score_data': {
                    'subscales': {
                        'depression': {'score': 6},
                        'anxiety': {'score': 10},
                        'stress': {'score': 8},
                    }
                },
            },
        ]
        result = self.service.calculate_insights(forms, 'form4')
        assert result['overall_trend'] == 'stable'

    def test_calculate_form4_insights_missing_subscales_returns_empty(self):
        """Form4: missing subscales in score_data returns empty insights."""
        forms = [
            {'score_data': {}},
            {'score_data': {'subscales': {'depression': {'score': 5}}}},
        ]
        result = self.service.calculate_insights(forms, 'form4')
        assert result == self.service._empty_insights()

    # --- Total-only insights (form2: higher is better, form3: lower is better) ---

    def test_calculate_insights_form2_improving(self):
        """Form2: total score increases (higher is better) → improving."""
        forms = [
            {'score_data': {'total_score': 20}},
            {'score_data': {'total_score': 28}},
        ]
        result = self.service.calculate_insights(forms, 'form2')
        assert result['overall_trend'] == 'improving'

    def test_calculate_insights_form2_declining(self):
        """Form2: total score decreases → declining."""
        forms = [
            {'score_data': {'total_score': 30}},
            {'score_data': {'total_score': 22}},
        ]
        result = self.service.calculate_insights(forms, 'form2')
        assert result['overall_trend'] == 'declining'

    def test_calculate_insights_form2_stable(self):
        """Form2: total score change within threshold → stable."""
        forms = [
            {'score_data': {'total_score': 25}},
            {'score_data': {'total_score': 26}},
        ]
        result = self.service.calculate_insights(forms, 'form2')
        assert result['overall_trend'] == 'stable'

    def test_calculate_insights_form3_improving(self):
        """Form3: total score decreases (lower is better) → improving."""
        forms = [
            {'score_data': {'total_score': 40}},
            {'score_data': {'total_score': 30}},
        ]
        result = self.service.calculate_insights(forms, 'form3')
        assert result['overall_trend'] == 'improving'

    def test_calculate_insights_form3_declining(self):
        """Form3: total score increases → declining."""
        forms = [
            {'score_data': {'total_score': 28}},
            {'score_data': {'total_score': 38}},
        ]
        result = self.service.calculate_insights(forms, 'form3')
        assert result['overall_trend'] == 'declining'

    def test_calculate_insights_form3_stable(self):
        """Form3: total score change within threshold → stable."""
        forms = [
            {'score_data': {'total_score': 35}},
            {'score_data': {'total_score': 36}},
        ]
        result = self.service.calculate_insights(forms, 'form3')
        assert result['overall_trend'] == 'stable'

    def test_calculate_insights_total_only_missing_score_data_returns_empty(self):
        """Total-only forms with missing score_data return empty insights."""
        forms = [
            {'score_data': None},
            {'score_data': {'total_score': 20}},
        ]
        result = self.service.calculate_insights(forms, 'form2')
        assert result == self.service._empty_insights()

        forms = [
            {},
            {'score_data': {'total_score': 20}},
        ]
        result = self.service.calculate_insights(forms, 'form2')
        assert result == self.service._empty_insights()

    def test_get_all_comparable_forms_empty_result(self):
        """get_all_comparable_forms returns dict with empty lists when no forms found."""
        with patch.object(
            self.service.form_status_service,
            'query_self_evaluation_forms',
            return_value=[],
        ):
            result = self.service.get_all_comparable_forms(
                user_id=1, is_self_evaluation=True
            )
            assert result.keys() == {'form1', 'form2', 'form3', 'form4'}
            for key in result:
                assert result[key] == []
