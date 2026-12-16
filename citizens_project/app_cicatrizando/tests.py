"""
How to run this app test suite:

1) Run all tests via quickstart:
	python quickstart.py test

2) Run a specific test class:
	python quickstart.py test [Classname]

3) Run a specific test method:
	python quickstart.py test [Classname].[method_name]

Note:
- Run these commands from the server-wounds/ directory.
- for more information on commands, check server-wounds/quickstart.py docstring 
"""

import io
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from PIL import Image
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.test import APITestCase

from app_cicatrizando.models import Observation, Patient, Provider, Wound, WoundEtiology, WoundLocation, WoundsUser

User = get_user_model()

class BaseTestClass(APITestCase):

	#auth urls
	google_login_url = "/auth/google/"
	specialist_registration_url = "/auth/register/specialist/"
	me_url = "/auth/me/"

	#features urls



	def _create_user_pre_registered_by_admin(self, *, email, full_name=""):
		first_name, _, last_name = full_name.strip().partition(" ") if full_name else ("", "", "")
		return get_user_model().objects.create_user(
			username=email,
			email=email,
			first_name=first_name,
			last_name=last_name,
		)

	def _create_user_with_wounds_profile(self, *, email, role="", full_name="", birth_date=None, city="", state=""):
		user = self._create_user_pre_registered_by_admin(email=email, full_name=full_name)
		wounds_user = WoundsUser.objects.create(
			user=user,
			birth_date=birth_date,
			state=state,
			city=city,
			role=role,
		)
		return user, wounds_user
	
	def _create_provider_or_patient(self, *, wounds_user: WoundsUser, role: str, **fields):
		if role == WoundsUser.Patient:
			return Patient.objects.create(wounds_user=wounds_user, **fields)
		if role == WoundsUser.Provider:
			return Provider.objects.create(wounds_user=wounds_user, **fields)
		raise ValueError("role must be WoundsUser.Patient or WoundsUser.Provider")

	def _auth_headers(self, access_token):
		return {"HTTP_AUTHORIZATION": "Bearer " + access_token}

# Authentication Tests
class AuthenticationErrorTests(BaseTestClass):
	def test_me_requires_authentication(self):
		response = self.client.get(self.me_url)

		self.assertEqual(response.status_code, 401)

	def test_specialist_registration_requires_authentication(self):
		response = self.client.post(
			self.specialist_registration_url,
			{
				"name": "Test User",
				"birth_date": "1990-01-01",
				"state": "SP",
				"city": "São Paulo",
				"professional_id": "COREN-SP 12345",
			},
			format="json",
		)

		self.assertEqual(response.status_code, 401)

	def test_google_login_requires_auth_code(self):
		response = self.client.post(
			self.google_login_url,
			{},
			format="json",
		)

		self.assertEqual(response.status_code, 400)
		self.assertIn("auth_code", response.data)

	@patch("app_cicatrizando.views.google_get_user_data")
	def test_google_login_fails_when_email_is_missing(self, mock_google_get_user_data):
		mock_google_get_user_data.side_effect = APIException("Google account does not have an email address")

		response = self.client.post(
			self.google_login_url,
			{"auth_code": "code-without-email"},
			format="json",
		)

		self.assertEqual(response.status_code, 500)

	def test_specialist_registration_requires_professional_id(self):
		user, wounds_user = self._create_user_with_wounds_profile(
			email="provider.missing.id@example.com",
		)

		self.client.force_authenticate(user=user)
		response = self.client.post(
			self.specialist_registration_url,
			{
				"name": "Test User",
				"birth_date": "1990-01-01",
				"state": "SP",
				"city": "São Paulo",
				# Missing professional_id
			},
			format="json",
		)

		self.assertEqual(response.status_code, 400)
		self.assertIn("professional_id", response.data)
		self.assertFalse(Provider.objects.filter(wounds_user=wounds_user).exists())

	def test_specialist_registration_validates_brazilian_state(self):
		user, _ = self._create_user_with_wounds_profile(
			email="invalid.state@example.com",
		)

		self.client.force_authenticate(user=user)
		response = self.client.post(
			self.specialist_registration_url,
			{
				"name": "Test User",
				"birth_date": "1990-01-01",
				"state": "XX",  # Invalid state
				"city": "São Paulo",
				"professional_id": "COREN-SP 12345",
			},
			format="json",
		)

		self.assertEqual(response.status_code, 400)
		self.assertIn("state", response.data)

	def test_patient_cannot_register_as_specialist(self):
		user, wounds_user = self._create_user_with_wounds_profile(
			email="patient.cannot.promote@example.com",
			role=WoundsUser.Patient,
		)

		self.client.force_authenticate(user=user)
		response = self.client.post(
			self.specialist_registration_url,
			{
				"name": "Patient User",
				"birth_date": "1990-01-01",
				"state": "SP",
				"city": "São Paulo",
				"professional_id": "COREN-SP 12345",
			},
			format="json",
		)

		self.assertEqual(response.status_code, 403)
		wounds_user.refresh_from_db()
		self.assertEqual(wounds_user.role, WoundsUser.Patient)
		self.assertFalse(Provider.objects.filter(wounds_user=wounds_user).exists())


class AuthenticationFlowTests(BaseTestClass):
	@patch("app_cicatrizando.views.google_get_user_data")
	def test_pre_registered_google_user_can_log_in_after_specialist_registration(self, mock_google_get_user_data):
		patient_email = "google.patient@example.com"
		mock_google_get_user_data.return_value = {
			"email": patient_email,
			"given_name": "Google",
			"family_name": "Patient",
			"sub": "google-sub-patient-001",
		}
		# The administrator creates the Django account before the specialist
		# adds the patient's app-specific profile and relationship.
		patient_user = self._create_user_pre_registered_by_admin(email=patient_email, full_name="Google Patient")

		specialist_user, specialist_wounds_user = self._create_user_with_wounds_profile(
			email="registering.specialist@example.com",
			role=WoundsUser.Provider,
			full_name="Registering Specialist",
		)
		provider = Provider.objects.create(
			wounds_user=specialist_wounds_user,
			professional_id="COREN-SP 99999",
		)
		self.client.force_authenticate(user=specialist_user)

		response = self.client.post(
			"/specialist/patient/register/",
			{
				"google_email": patient_email,
			},
			format="json",
		)

		self.assertEqual(response.status_code, 201)
		self.assertEqual(User.objects.filter(email=patient_email).count(), 1)
		self.assertEqual(User.objects.get(email=patient_email), patient_user)
		patient_wounds_user = WoundsUser.objects.get(user=patient_user)
		self.assertEqual(WoundsUser.objects.filter(user=patient_user).count(), 1)
		patient = Patient.objects.get(wounds_user=patient_wounds_user)
		self.assertEqual(response.data["id"], patient.id)
		self.assertTrue(patient.assigned_providers.filter(pk=provider.pk).exists())

		login_response = self.client.post(
			self.google_login_url,
			{"auth_code": "google-auth-code-patient"},
			format="json",
		)
		self.assertEqual(login_response.status_code, 200)
		self.assertEqual(login_response.data["email"], patient_email)

	@patch("app_cicatrizando.views.google_get_user_data")
	def test_google_login_rejects_unregistered_email_without_creating_account(self, mock_google_get_user_data):
		mock_google_get_user_data.return_value = {
			"email": "new.user@example.com",
			"given_name": "New",
			"family_name": "User",
			"sub": "google-sub-new-001",
		}

		response = self.client.post(
			self.google_login_url,
			{"auth_code": "google-auth-code-new"},
			format="json",
		)

		self.assertEqual(response.status_code, 403)
		self.assertEqual(response.data["detail"], "This email is not pre-registered.")
		self.assertFalse(User.objects.filter(email="new.user@example.com").exists())
		self.assertFalse(WoundsUser.objects.filter(user__email="new.user@example.com").exists())

	@patch("app_cicatrizando.views.google_get_user_data")
	def test_google_login_existing_user_returns_200(self, mock_google_get_user_data):
		# Create existing user with complete registration
		user, wounds_user = self._create_user_with_wounds_profile(
			email="existing.user@example.com",
			full_name="Existing User",
			role=WoundsUser.Provider,
			birth_date=date(1990, 1, 1),
			state="SP",
			city="São Paulo",
		)
		Provider.objects.create(
			wounds_user=wounds_user,
			professional_id="COREN-SP 12345",
		)

		mock_google_get_user_data.return_value = {
			"email": "existing.user@example.com",
			"given_name": "Existing",
			"family_name": "User",
			"sub": "google-sub-existing-001",
		}

		response = self.client.post(
			self.google_login_url,
			{"auth_code": "google-auth-code-existing"},
			format="json",
		)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.data["role"], "specialist")
		self.assertTrue(response.data["registration_complete"])

	@patch("app_cicatrizando.views.google_get_user_data")
	def test_full_specialist_registration_flow(self, mock_google_get_user_data):
		# The administrator creates the Django account before first Google login.
		user = self._create_user_pre_registered_by_admin(
			email="new.specialist@example.com",
		)
		mock_google_get_user_data.return_value = {
			"email": "new.specialist@example.com",
			"name": "Dr. João Silva",
			"sub": "google-sub-specialist-001",
		}

		login_response = self.client.post(
			self.google_login_url,
			{"auth_code": "google-auth-code-specialist"},
			format="json",
		)

		self.assertEqual(login_response.status_code, 201)
		self.assertFalse(login_response.data["registration_complete"])
		self.assertEqual(User.objects.filter(username="new.specialist@example.com").count(), 1)
		self.assertTrue(WoundsUser.objects.filter(user=user).exists())
		access_token = login_response.data["access"]

		# Step 2: Complete specialist registration
		registration_response = self.client.post(
			self.specialist_registration_url,
			{
				"name": "Dr. João Silva",
				"birth_date": "1985-03-15",
				"state": "SP",
				"city": "São Paulo",
				"professional_id": "COREN-SP 123456",
				"contact_phone": "11999998888",
				"contact_email": "joao.silva@hospital.com",
			},
			format="json",
			**self._auth_headers(access_token),
		)

		self.assertEqual(registration_response.status_code, 201)
		self.assertEqual(registration_response.data["message"], "Specialist registered successfully")
		self.assertEqual(registration_response.data["user"]["name"], "Dr. João Silva")
		self.assertEqual(registration_response.data["user"]["state"], "SP")
		self.assertEqual(registration_response.data["user"]["role"], "specialist")
		self.assertEqual(registration_response.data["specialist"]["professional_id"], "COREN-SP 123456")

		# Step 3: Verify /me endpoint
		me_response = self.client.get(
			self.me_url,
			**self._auth_headers(access_token),
		)

		self.assertEqual(me_response.status_code, 200)
		self.assertEqual(me_response.data["email"], "new.specialist@example.com")
		self.assertEqual(me_response.data["name"], "Dr. João Silva")
		self.assertEqual(me_response.data["role"], "specialist")
		self.assertTrue(me_response.data["registration_complete"])
		self.assertIsNotNone(me_response.data["specialist"])
		self.assertEqual(me_response.data["specialist"]["professional_id"], "COREN-SP 123456")

	def test_me_endpoint_incomplete_registration(self):
		user, _ = self._create_user_with_wounds_profile(
			email="incomplete@example.com",
		)

		self.client.force_authenticate(user=user)
		response = self.client.get(self.me_url)

		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.data["email"], "incomplete@example.com")
		self.assertIsNone(response.data["role"])
		self.assertFalse(response.data["registration_complete"])
		self.assertIsNone(response.data.get("specialist"))

	def test_specialist_registration_updates_existing_wounds_user(self):
		user, wounds_user = self._create_user_with_wounds_profile(
			email="update.specialist@example.com",
		)

		self.client.force_authenticate(user=user)
		response = self.client.post(
			self.specialist_registration_url,
			{
				"name": "Updated Name",
				"birth_date": "1990-06-20",
				"state": "RJ",
				"city": "Rio de Janeiro",
				"professional_id": "COREN-RJ 654321",
				"contact_phone": "21988887777",
				"contact_email": "updated@hospital.com",
			},
			format="json",
		)

		self.assertEqual(response.status_code, 201)

		# Verify WoundsUser was updated
		wounds_user.refresh_from_db()
		user.refresh_from_db()
		self.assertEqual(user.get_full_name(), "Updated Name")
		self.assertEqual(wounds_user.state, "RJ")
		self.assertEqual(wounds_user.city, "Rio de Janeiro")
		self.assertEqual(wounds_user.role, WoundsUser.Provider)

		# Verify Provider was created
		provider = Provider.objects.get(wounds_user=wounds_user)
		self.assertEqual(provider.professional_id, "COREN-RJ 654321")
		self.assertEqual(provider.contact_phone, "21988887777")
		self.assertEqual(provider.contact_email, "updated@hospital.com")

	def test_specialist_registration_state_is_uppercased(self):
		user, _ = self._create_user_with_wounds_profile(
			email="lowercase.state@example.com",
		)

		self.client.force_authenticate(user=user)
		response = self.client.post(
			self.specialist_registration_url,
			{
				"name": "Test User",
				"birth_date": "1990-01-01",
				"state": "sp",  # lowercase
				"city": "São Paulo",
				"professional_id": "COREN-SP 12345",
			},
			format="json",
		)

		self.assertEqual(response.status_code, 201)
		self.assertEqual(response.data["user"]["state"], "SP")  # Should be uppercased

# Features Tests

class ProviderFeaturesTests(BaseTestClass):

	def setUp(self):
		super().setUp()
		# Use the proper instance method to create a user and assign to self
		self.user, self.woundsuser = self._create_user_with_wounds_profile(
			email="provider@example.com",
			role="Pr"
		)

class WoundMVPTests(APITestCase):
    def setUp(self):
        # Create a specialist
        self.specialist_user = User.objects.create_user(username='specialist@example.com', email='specialist@example.com', first_name='Dr.', last_name='Specialist')
        self.specialist_wounds_user = WoundsUser.objects.create(user=self.specialist_user, role=WoundsUser.Provider, state='SP', city='São Paulo')
        self.provider = Provider.objects.create(wounds_user=self.specialist_wounds_user, professional_id='COREN-SP 12345')

        # Create a patient
        self.patient_user = User.objects.create_user(username='patient@example.com', email='patient@example.com', first_name='John', last_name='Doe')
        self.patient_wounds_user = WoundsUser.objects.create(user=self.patient_user, role=WoundsUser.Patient, state='SP', city='São Paulo')
        self.patient = Patient.objects.create(wounds_user=self.patient_wounds_user)
        self.patient.assigned_providers.add(self.provider)

        # URLs
        self.wounds_url = '/wounds/'

    def test_specialist_can_create_wound_and_observation(self):
        self.client.force_authenticate(user=self.specialist_user)
        
        # 1. Create Wound
        wound_data = {
            "patient": self.patient.id,
            "etiology": WoundEtiology.DIABETIC_FOOT,
            "location": WoundLocation.HALLUX
        }
        response = self.client.post(self.wounds_url, wound_data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        wound_id = response.data['id']
        
        # 2. Create Observation
        obs_url = f'{self.wounds_url}{wound_id}/observations/'
        obs_data = {
            "pain_level": 5,
            "pain_increased": True,
            "has_exudate": True,
            "exudate_amount": "Médio",
            "exudate_type": "Seroso",
            "tissue_type": "Granulação",
            "dressing_changes": 1,
            "has_swelling": True,
            "periwound_skin": "Eritema menor que 2 cm",
            "wound_edge": "Bem definidas, não aderidas à base da ferida",
            "fever_24h": False,
            "extra_notes": "Specialist confidential note",
            "patient_guidelines": "Keep it clean"
        }
        response = self.client.post(obs_url, obs_data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['extra_notes'], "Specialist confidential note")
        self.assertTrue(response.data['pain_increased'])
        self.assertTrue(response.data['has_exudate'])
        self.assertTrue(response.data['has_swelling'])

    def test_patient_access_and_privacy(self):
        # Create a wound and observation first
        wound = Wound.objects.create(
            patient=self.patient,
            etiology=WoundEtiology.PRESSURE_INJURY,
            location=WoundLocation.CALCANEAL
        )
        Observation.objects.create(
            wound=wound,
            author=self.specialist_wounds_user,
            pain_level=3,
            pain_increased=True,
            has_exudate=True,
            exudate_amount="Pouco",
            exudate_type="Seroso",
            tissue_type="Epitelização",
            dressing_changes=1,
            periwound_skin="Eritema menor que 2 cm",
            has_swelling=True,
            wound_edge="Definidas, contorno claramente visível, aderidas, niveladas com a base da ferida",
            fever_24h=False,
            extra_notes="Specialist secret note",
            patient_guidelines="Guideline for patient"
        )

        self.client.force_authenticate(user=self.patient_user)
        
        # 1. Patient should see their wound
        response = self.client.get(self.wounds_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['id'], wound.id)

        # 2. Patient should see observations but NOT extra_notes from specialist
        obs_url = f'{self.wounds_url}{wound.id}/observations/'
        response = self.client.get(obs_url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertIsNone(response.data[0]['extra_notes'])
        self.assertEqual(response.data[0]['patient_guidelines'], "Guideline for patient")
        self.assertTrue(response.data[0]['pain_increased'])
        self.assertTrue(response.data[0]['has_exudate'])
        self.assertTrue(response.data[0]['has_swelling'])

    def test_patient_cannot_create_wound(self):
        self.client.force_authenticate(user=self.patient_user)
        wound_data = {
            "patient": self.patient.id,
            "etiology": WoundEtiology.DIABETIC_FOOT,
            "location": WoundLocation.HALLUX
        }
        response = self.client.post(self.wounds_url, wound_data, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_specialist_only_sees_assigned_patients_wounds(self):
        # Create another patient NOT assigned to this specialist
        other_user = User.objects.create_user(username='other@example.com', email='other@example.com')
        other_wounds_user = WoundsUser.objects.create(user=other_user, role=WoundsUser.Patient)
        other_patient = Patient.objects.create(wounds_user=other_wounds_user)
        
        Wound.objects.create(
            patient=other_patient,
            etiology=WoundEtiology.SURGICAL,
            location=WoundLocation.KNEE_ANTERIOR
        )

        self.client.force_authenticate(user=self.specialist_user)
        response = self.client.get(self.wounds_url)
        # Should only see John Doe's wound (none created yet in this test for John Doe, so 0)
        self.assertEqual(len(response.data), 0)

    def test_specialist_can_upload_image_with_observation(self):
        self.client.force_authenticate(user=self.specialist_user)
        
        # 1. Create Wound
        wound = Wound.objects.create(
            patient=self.patient,
            etiology=WoundEtiology.DIABETIC_FOOT,
            location=WoundLocation.HALLUX
        )
        
        # 2. Create Dummy Image
        file_io = io.BytesIO()
        image = Image.new('RGB', (100, 100), color='red')
        image.save(file_io, 'JPEG')
        file_io.seek(0)
        file_io.name = 'test_wound.jpg'

        # 3. Upload Observation with Image
        obs_url = f'{self.wounds_url}{wound.id}/observations/'
        obs_data = {
            "pain_level": 5,
            "pain_increased": True,
            "has_exudate": True,
            "exudate_amount": "Médio",
            "exudate_type": "Seroso",
            "tissue_type": "Granulação",
            "dressing_changes": 1,
            "has_swelling": True,
            "periwound_skin": "Eritema menor que 2 cm",
            "wound_edge": "Bem definidas, não aderidas à base da ferida",
            "fever_24h": False,
            "image": file_io
        }
        
        # We must use format='multipart' for file uploads
        response = self.client.post(obs_url, obs_data, format='multipart')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('image', response.data)
        self.assertIsNotNone(response.data['image'])
        # Verification of the URL (it should point to our S3/SeaweedFS endpoint)
        self.assertIn('wounds/observations/test_wound', response.data['image'])

    def test_provider_can_fill_provider_observation_data(self):
        self.client.force_authenticate(user=self.specialist_user)

        wound = Wound.objects.create(
            patient=self.patient,
            etiology=WoundEtiology.DIABETIC_FOOT,
            location=WoundLocation.HALLUX,
        )

        file_io = io.BytesIO()
        image = Image.new('RGB', (100, 100), color='red')
        image.save(file_io, 'JPEG')
        file_io.seek(0)
        file_io.name = 'provider_observation.jpg'

        response = self.client.post(
            f'{self.wounds_url}{wound.id}/observations/',
            {
                'pain_level': 4,
                'pain_increased': True,
                'has_exudate': True,
                'exudate_amount': 'Médio',
                'exudate_type': 'Seroso',
                'tissue_type': 'Granulação',
                'has_swelling': True,
                'periwound_skin': 'Eritema menor que 2 cm',
                'wound_edge': 'Bem definidas, não aderidas à base da ferida',
                'image': file_io,
            },
            format='multipart',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        observation = Observation.objects.get(wound=wound)
        self.assertEqual(observation.author, self.specialist_wounds_user)
        self.assertEqual(observation.exudate_amount, 'Médio')
        self.assertEqual(observation.exudate_type, 'Seroso')
        self.assertEqual(observation.tissue_type, 'Granulação')
        self.assertTrue(observation.pain_increased)
        self.assertTrue(observation.has_exudate)
        self.assertTrue(observation.has_swelling)
        self.assertEqual(observation.periwound_skin, 'Eritema menor que 2 cm')
        self.assertEqual(observation.wound_edge, 'Bem definidas, não aderidas à base da ferida')
        self.assertTrue(observation.image.name.startswith('observations/provider_observation'))
        self.assertTrue(observation.image.name.endswith('.jpg'))

    def test_patient_can_fill_patient_observation_data(self):
        self.client.force_authenticate(user=self.patient_user)

        wound = Wound.objects.create(
            patient=self.patient,
            etiology=WoundEtiology.PRESSURE_INJURY,
            location=WoundLocation.CALCANEAL,
        )

        response = self.client.post(
            f'{self.wounds_url}{wound.id}/observations/',
            {
                'pain_level': 7,
                'pain_increased': True,
                'has_exudate': True,
                'exudate_increased': True,
                'exudate_amount': 'Muito',
                'change_in_exudate_color': True,
                'exudate_color': 'Amarelado',
                'has_swelling': True,
                'redness_increased': True,
                'periwound_skin': 'Eritema menor que 2 cm',
                'wound_edge': 'Definidas, contorno claramente visível, aderidas, niveladas com a base da ferida',
                'odor_change': True,
                'fever_24h': True,
            },
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        observation = Observation.objects.get(wound=wound)
        self.assertEqual(observation.author, self.patient_wounds_user)
        self.assertEqual(observation.pain_level, 7)
        self.assertTrue(observation.exudate_increased)
        self.assertEqual(observation.exudate_amount, 'Muito')
        self.assertTrue(observation.change_in_exudate_color)
        self.assertEqual(observation.exudate_color, 'Amarelado')
        self.assertTrue(observation.pain_increased)
        self.assertTrue(observation.has_exudate)
        self.assertTrue(observation.has_swelling)
        self.assertTrue(observation.redness_increased)
        self.assertEqual(observation.periwound_skin, 'Eritema menor que 2 cm')
        self.assertEqual(observation.wound_edge, 'Definidas, contorno claramente visível, aderidas, niveladas com a base da ferida')
        self.assertTrue(observation.odor_change)
        self.assertTrue(observation.fever_24h)
