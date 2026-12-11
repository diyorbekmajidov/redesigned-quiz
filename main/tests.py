import json
from datetime import datetime, timezone
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from student.models import Student, StudentGroup
from .models import (
    Option, PsychologicalCategory, PsychologicalResult, PsychologicalScale,
    PsychologicalScaleResult, Question, Quiz, QuizAttempt, UserResponse,
)


class QuizIntegrityTests(TestCase):
    def setUp(self):
        self.admin_user = User.objects.create_user(username='test-admin', is_staff=True)
        self.student = Student.objects.create(
            student_name='Test Student',
            hemis_id='hemis-test-1',
            student_id_number='student-test-1',
            studentStatus='active',
            paymentForm='grant',
            faculty='Test Faculty',
            level='1-kurs',
            education_type='Bakalavr',
            gender='Ayol',
            semester='1-semestr',
        )
        self.quiz = Quiz.objects.create(
            title='Test quiz',
            created_by=self.admin_user,
        )
        self.question = Question.objects.create(
            quiz=self.quiz,
            question_text='Test question',
            score=1,
            order=1,
        )
        self.option = Option.objects.create(
            question=self.question,
            option_text='Correct option',
            is_correct=True,
        )

    def test_psychological_passport_works_without_test_result(self):
        self.client.force_login(self.admin_user)

        response = self.client.get(reverse('admin_psychological_passports'))
        detail_response = self.client.get(
            reverse(
                'admin_psychological_passport_detail',
                kwargs={'student_id': self.student.pk},
            )
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Barcha talabalar')
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(detail_response, 'Hali psixologik test topshirilmagan')

    def test_response_rejects_question_from_another_quiz(self):
        other_quiz = Quiz.objects.create(
            title='Other quiz',
            created_by=self.admin_user,
        )
        other_question = Question.objects.create(
            quiz=other_quiz,
            question_text='Other question',
            score=1,
            order=1,
        )
        other_option = Option.objects.create(
            question=other_question,
            option_text='Other option',
            is_correct=True,
        )
        attempt = QuizAttempt.objects.create(student=self.student, quiz=self.quiz)

        with self.assertRaises(ValidationError):
            UserResponse.objects.create(
                attempt=attempt,
                question=other_question,
                selected_option=other_option,
            )

    def test_completed_attempt_calculates_result_inside_lifecycle(self):
        attempt = QuizAttempt.objects.create(student=self.student, quiz=self.quiz)
        UserResponse.objects.create(
            attempt=attempt,
            question=self.question,
            selected_option=self.option,
        )

        self.assertTrue(attempt.complete_attempt())
        attempt.refresh_from_db()

        self.assertEqual(attempt.status, 'completed')
        self.assertEqual(attempt.result.correct_answers, 1)
        self.assertEqual(attempt.result.total_score, 1)


class AdminPsychologicalStatisticsTests(TestCase):
    report_time = datetime(2026, 3, 15, tzinfo=timezone.utc)

    @classmethod
    def setUpTestData(cls):
        cls.staff = User.objects.create_user(username='stats-admin', is_staff=True)
        cls.quiz = Quiz.objects.create(
            title='Primary quiz', created_by=cls.staff, quiz_type='psychological',
        )
        cls.other_quiz = Quiz.objects.create(
            title='Other quiz', created_by=cls.staff, quiz_type='psychological',
        )
        cls.scale = PsychologicalScale.objects.create(quiz=cls.quiz, name='Primary scale')
        second_scale = PsychologicalScale.objects.create(quiz=cls.quiz, name='Second scale', order=1)
        other_scale = PsychologicalScale.objects.create(quiz=cls.other_quiz, name='Other scale')
        green = cls.create_category(cls.scale, 'green')
        red = cls.create_category(cls.scale, 'red')
        cls.orange = cls.create_category(second_scale, 'orange')
        other_green = cls.create_category(other_scale, 'green')

        cls.group = StudentGroup.objects.create(group_code='A', group_name='Group A')
        other_group = StudentGroup.objects.create(group_code='B', group_name='Group B')
        cls.student = Student.objects.create(
            hemis_id='stats-a', faculty='Education', level='1', group=cls.group,
        )
        second_student = Student.objects.create(
            hemis_id='stats-b', faculty='Education', level='2', group=other_group,
        )
        other_faculty = Student.objects.create(
            hemis_id='stats-c', faculty='Languages', level='1', group=other_group,
        )
        unassigned = Student.objects.create(hemis_id='stats-d', level='1')

        cls.february_result = cls.create_result(
            cls.student, cls.quiz, datetime(2026, 2, 1, tzinfo=timezone.utc),
            [(cls.scale, green, 2), (second_scale, cls.orange, 10)],
        )
        cls.create_result(
            second_student, cls.quiz, datetime(2026, 3, 1, tzinfo=timezone.utc), [(cls.scale, red, 8)],
        )
        cls.create_result(
            other_faculty, cls.quiz, datetime(2025, 5, 31, 23, 59, 59, tzinfo=timezone.utc), [(cls.scale, red, 10)],
        )
        cls.create_result(
            cls.student, cls.other_quiz, datetime(2026, 3, 2, tzinfo=timezone.utc), [(other_scale, other_green, 3)],
        )
        cls.create_result(
            unassigned, cls.quiz, datetime(2026, 2, 10, tzinfo=timezone.utc), [(cls.scale, None, 4)],
        )

    @staticmethod
    def create_category(scale, color):
        return PsychologicalCategory.objects.create(
            scale=scale, name=color.title(), color=color, min_score=0, max_score=20,
        )

    @staticmethod
    def create_result(student, quiz, created_at, scores):
        attempt = QuizAttempt.objects.create(student=student, quiz=quiz, status='completed')
        result = PsychologicalResult.objects.create(
            attempt=attempt, total_questions=1, answered_questions=1, unanswered=0,
        )
        PsychologicalResult.objects.filter(pk=result.pk).update(created_at=created_at)
        PsychologicalScaleResult.objects.bulk_create(
            PsychologicalScaleResult(result=result, scale=scale, category=category, total_score=score)
            for scale, category, score in scores
        )
        return result

    def setUp(self):
        self.client.force_login(self.staff)
        self.url = reverse('admin_psychological_stats')

    def test_report_aggregates_results_and_categories(self):
        with patch('main.views.timezone_now', return_value=self.report_time):
            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_results'], 5)
        self.assertEqual(response.context['color_counts'], {'green': 2, 'yellow': 0, 'orange': 1, 'red': 2})
        self.assertEqual(response.context['green_pct'], 40.0)
        self.assertEqual(
            json.loads(response.context['group_chart_data']),
            {'labels': ['Group A', 'Group B'], 'values': [2, 2]},
        )
        faculty = json.loads(response.context['faculty_chart_data'])
        self.assertEqual(dict(zip(faculty['labels'], faculty['red'])), {'Education': 1, 'Languages': 1})

        timeline = json.loads(response.context['timeline_chart_data'])
        self.assertEqual(len(timeline['labels']), 10)
        self.assertEqual(timeline['labels'][0], 'Jun 2025')
        self.assertEqual(timeline['labels'][-3:], ['Jan 2026', 'Feb 2026', 'Mar 2026'])
        self.assertEqual(timeline['green'][-3:], [0, 1, 1])
        self.assertEqual(timeline['orange'][-3:], [0, 1, 0])
        self.assertEqual(sum(timeline['red']), 1)

        scales = {scale['scale_name']: scale for scale in response.context['scale_stats']}
        self.assertEqual(scales['Primary scale']['total_results'], 4)
        self.assertEqual(scales['Primary scale']['avg_score'], 6.0)
        self.assertEqual(scales['Primary scale']['category_stats'][0]['count'], 2)
        self.assertIn(
            {'category_name': 'Nomalum', 'color': 'none', 'count': 1, 'pct': 25.0},
            scales['Primary scale']['category_stats'],
        )

    def test_filters_apply_to_charts_and_recent_results(self):
        filters = {'quiz': self.quiz.pk, 'faculty': 'Education', 'level': '1', 'group': self.group.pk}
        with patch('main.views.timezone_now', return_value=self.report_time):
            for field, count in [('quiz', 4), ('faculty', 3), ('level', 4), ('group', 2)]:
                with self.subTest(filter=field):
                    response = self.client.get(self.url, {field: filters[field]})
                    self.assertEqual(response.context['total_results'], count)
            response = self.client.get(self.url, filters)
            empty_response = self.client.get(self.url, {'faculty': 'Missing'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['total_results'], 1)
        self.assertEqual(response.context['color_counts'], {'green': 1, 'yellow': 0, 'orange': 1, 'red': 0})
        self.assertEqual(json.loads(response.context['faculty_chart_data'])['labels'], ['Education'])
        self.assertEqual(json.loads(response.context['group_chart_data'])['values'], [1])
        self.assertEqual(json.loads(response.context['timeline_chart_data'])['green'][-2:], [1, 0])
        self.assertEqual(json.loads(response.context['scale_chart_data'])['avg_scores'], [2.0, 10.0])
        recent = response.context['recent_results']
        self.assertEqual([result['id'] for result in recent], [self.february_result.pk])
        self.assertEqual({tag['color'] for tag in recent[0]['color_tags']}, {'green', 'orange'})
        self.assertEqual(empty_response.status_code, 200)
        self.assertEqual(empty_response.context['total_results'], 0)

    def test_query_count_stays_constant_and_recent_results_are_capped(self):
        with CaptureQueriesContext(connection) as baseline_queries:
            self.client.get(self.url)

        for index in range(31):
            group = StudentGroup.objects.create(group_code=f'G{index}', group_name=f'Group {index}')
            student = Student.objects.create(hemis_id=f'growth-{index}', faculty=f'Faculty {index}', group=group)
            self.create_result(student, self.quiz, self.report_time, [(self.scale, None, 0)])

        with CaptureQueriesContext(connection) as more_results_queries:
            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(more_results_queries), len(baseline_queries))
        self.assertEqual(response.context['total_results'], 36)
        self.assertEqual(len(response.context['recent_results']), 30)
