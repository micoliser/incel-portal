from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from common.permissions import has_global_access
from organization.models import Department, Role, Team, Unit

User = get_user_model()

# What the user serializer reads besides the user row. List views load users
# with these so the cost of a page does not grow with the number of users.
USER_PROFILE_RELATED = (
    'staff_profile__role',
    'staff_profile__department',
    'staff_profile__unit',
    'staff_profile__team',
)
USER_PROFILE_PREFETCH = ('managed_departments', 'managed_units', 'managed_teams')


def with_profile(queryset):
    """A user queryset loaded with everything UserWithProfileSerializer reads."""
    return queryset.select_related(*USER_PROFILE_RELATED).prefetch_related(*USER_PROFILE_PREFETCH)


def _managed(user, relation):
    """The groups a user leads, from the prefetched list when there is one."""
    return list(getattr(user, relation).all())


class UserWithProfileSerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()
    role_code = serializers.SerializerMethodField()
    role_id = serializers.SerializerMethodField()
    department = serializers.SerializerMethodField()
    department_id = serializers.SerializerMethodField()
    unit_id = serializers.SerializerMethodField()
    unit_name = serializers.SerializerMethodField()
    team_id = serializers.SerializerMethodField()
    team_name = serializers.SerializerMethodField()
    has_global_access = serializers.SerializerMethodField()
    is_manager = serializers.SerializerMethodField()
    manager_scope = serializers.SerializerMethodField()
    department_code = serializers.SerializerMethodField()
    can_manage_inventory = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id',
            'username',
            'email',
            'first_name',
            'last_name',
            'is_active',
            'role',
            'role_code',
            'role_id',
            'department',
            'department_id',
            'department_code',
            'unit_id',
            'unit_name',
            'team_id',
            'team_name',
            'has_global_access',
            'is_manager',
            'manager_scope',
            'can_manage_inventory',
            'avatar_url',
        ]

    def _profile(self, obj):
        return getattr(obj, 'staff_profile', None)

    def get_avatar_url(self, obj):
        profile = self._profile(obj)
        return (profile.avatar_url if profile else '') or None

    def get_can_manage_inventory(self, obj):
        from inventory.permissions import can_manage_inventory

        return can_manage_inventory(obj)

    def get_has_global_access(self, obj):
        return has_global_access(obj)

    def get_is_manager(self, obj):
        if has_global_access(obj):
            return True
        return (
            bool(_managed(obj, 'managed_departments'))
            or bool(_managed(obj, 'managed_units'))
            or bool(_managed(obj, 'managed_teams'))
        )

    def get_manager_scope(self, obj):
        if not obj or not obj.is_authenticated:
            return None
        if has_global_access(obj):
            return {
                'role_type': 'global',
                'title': 'Global Oversight',
                'scope_name': 'All Departments',
                'description': 'Viewing company-wide tasks across all departments and units.',
            }
        if bool(_managed(obj, 'managed_departments')):
            names = ', '.join(group.name for group in _managed(obj, 'managed_departments'))
            return {
                'role_type': 'department',
                'title': 'Department Line Manager',
                'scope_name': names,
                'description': f'Viewing all tasks related to the {names} department.',
            }
        if bool(_managed(obj, 'managed_units')):
            names = ', '.join(group.name for group in _managed(obj, 'managed_units'))
            return {
                'role_type': 'unit',
                'title': 'Unit Supervisor',
                'scope_name': names,
                'description': f'Viewing all tasks related to the {names} unit.',
            }
        if bool(_managed(obj, 'managed_teams')):
            names = ', '.join(group.name for group in _managed(obj, 'managed_teams'))
            return {
                'role_type': 'team',
                'title': 'Team Lead',
                'scope_name': names,
                'description': f'Viewing all tasks related to the {names} team.',
            }
        return None

    def get_role(self, obj):
        profile = self._profile(obj)
        return profile.display_title if profile else "Staff"

    def get_role_code(self, obj):
        profile = self._profile(obj)
        return profile.role.code if profile and profile.role else None

    def get_role_id(self, obj):
        profile = self._profile(obj)
        if profile and profile.role_id:
            return str(profile.role_id)
        return None

    def get_department(self, obj):
        profile = self._profile(obj)
        if not profile or not profile.department:
            return None
        return profile.department.name

    def get_department_id(self, obj):
        profile = self._profile(obj)
        if not profile:
            return None
        return profile.department_id

    def get_department_code(self, obj):
        profile = self._profile(obj)
        if not profile or not profile.department:
            return None
        return profile.department.code

    def get_unit_id(self, obj):
        profile = self._profile(obj)
        if not profile:
            return None
        return profile.unit_id

    def get_unit_name(self, obj):
        profile = self._profile(obj)
        if not profile or not profile.unit:
            return None
        return profile.unit.name

    def get_team_id(self, obj):
        profile = self._profile(obj)
        if not profile:
            return None
        return profile.team_id

    def get_team_name(self, obj):
        profile = self._profile(obj)
        if not profile or not profile.team:
            return None
        return profile.team.name


class MeSerializer(UserWithProfileSerializer):
    """The signed-in user (GET /me), with rights that cost queries to work out,
    so they are not repeated for every row of the user list."""

    can_view_clients = serializers.SerializerMethodField()
    can_manage_clients = serializers.SerializerMethodField()
    can_view_cash_clients = serializers.SerializerMethodField()
    can_manage_cash_clients = serializers.SerializerMethodField()
    can_view_requests = serializers.SerializerMethodField()
    can_submit_requests = serializers.SerializerMethodField()
    can_approve_requests = serializers.SerializerMethodField()
    request_services = serializers.SerializerMethodField()
    submit_services = serializers.SerializerMethodField()
    can_see_review = serializers.SerializerMethodField()
    can_review_requests = serializers.SerializerMethodField()
    can_export_requests = serializers.SerializerMethodField()
    # Tourism Accounts records credit client repayments (2026-12-18).
    can_record_repayments = serializers.SerializerMethodField()
    # Salespeople (2026-12-21): the clients and requests pages hold only their own clients'.
    own_clients_only = serializers.SerializerMethodField()
    # Tourism Accounts (2026-12-21): the review page is their Reviewed tab, reviewed requests only.
    reviewed_tab_only = serializers.SerializerMethodField()
    # Superusers (2026-12-21): who does what at each stage of a service request.
    can_set_up_requests = serializers.SerializerMethodField()
    # Salespeople who do not export otherwise (2026-12-21): a file of their own clients' requests.
    can_export_own_clients = serializers.SerializerMethodField()
    # Tourism Accounts (2026-12-21): confirms that cash payments arrived.
    can_confirm_payments = serializers.SerializerMethodField()

    class Meta(UserWithProfileSerializer.Meta):
        fields = UserWithProfileSerializer.Meta.fields + [
            'can_view_clients', 'can_manage_clients', 'can_view_requests', 'can_submit_requests',
            'can_approve_requests', 'request_services', 'submit_services', 'can_see_review',
            'can_review_requests', 'can_export_requests', 'can_view_cash_clients', 'can_manage_cash_clients',
            'can_record_repayments', 'own_clients_only', 'reviewed_tab_only',
            'can_set_up_requests', 'can_export_own_clients', 'can_confirm_payments',
        ]

    def _involved(self, obj):
        """The user's service request audiences, worked out once for all the flags below."""
        from service_requests.access import involvement

        if getattr(self, '_involvement_for', None) != obj.pk:
            self._involvement, self._involvement_for = involvement(obj), obj.pk
        return self._involvement

    def get_can_view_requests(self, obj):
        from service_requests.access import can_view_requests

        return can_view_requests(obj, involved=self._involved(obj))

    def get_can_submit_requests(self, obj):
        from service_requests.access import can_submit

        return can_submit(obj, involved=self._involved(obj))

    def get_request_services(self, obj):
        """The services whose requests this user sees (besides their own). For a
        salesperson every service: their clients' requests can be of any."""
        from service_requests.access import viewable_services
        from service_requests.models import Service

        if self._is_salesperson(obj):
            return list(Service.values)
        return viewable_services(obj, involved=self._involved(obj))

    def _is_salesperson(self, obj):
        from service_requests.access import is_salesperson

        cache = self.__dict__.setdefault('_salesperson_cache', {})
        if obj.pk not in cache:
            cache[obj.pk] = is_salesperson(obj)
        return cache[obj.pk]

    def get_own_clients_only(self, obj):
        return self._is_salesperson(obj) and not self._client_rights(obj)['view']

    def get_can_export_own_clients(self, obj):
        return self._is_salesperson(obj) and not self.get_can_export_requests(obj)

    def get_can_set_up_requests(self, obj):
        return obj.is_superuser

    def get_reviewed_tab_only(self, obj):
        from service_requests.access import reviewed_tab_only

        return reviewed_tab_only(obj, involved=self._involved(obj))

    def get_submit_services(self, obj):
        from service_requests.access import submittable_services

        return submittable_services(obj, involved=self._involved(obj))

    def get_can_see_review(self, obj):
        from service_requests.access import can_see_review

        return can_see_review(obj, involved=self._involved(obj))

    def get_can_review_requests(self, obj):
        from service_requests.access import can_review

        return can_review(obj, involved=self._involved(obj))

    def get_can_export_requests(self, obj):
        from service_requests.export import can_export

        return can_export(obj, involved=self._involved(obj))

    def get_can_confirm_payments(self, obj):
        from service_requests.access import can_confirm_payments

        return can_confirm_payments(obj, involved=self._involved(obj))

    def get_can_record_repayments(self, obj):
        from service_requests.access import can_pay_out

        return can_pay_out(obj, involved=self._involved(obj))

    def get_can_approve_requests(self, obj):
        """The Approvals page: approvers, and Internal Control for refunds to recommend."""
        from service_requests.access import can_approve, can_recommend

        involved = self._involved(obj)
        return can_approve(obj, involved=involved) or can_recommend(obj, involved=involved)

    def _client_rights(self, obj):
        """The four client rights, worked out once per user."""
        from clients.permissions import client_rights

        cache = self.__dict__.setdefault('_client_rights_cache', {})
        if obj.pk not in cache:
            cache[obj.pk] = client_rights(obj, involved=self._involved(obj))
        return cache[obj.pk]

    def get_can_view_clients(self, obj):
        return self._client_rights(obj)['view'] or self._is_salesperson(obj)

    def get_can_manage_clients(self, obj):
        return self._client_rights(obj)['manage']

    def get_can_view_cash_clients(self, obj):
        return self._client_rights(obj)['view_cash'] or self._is_salesperson(obj)

    def get_can_manage_cash_clients(self, obj):
        return self._client_rights(obj)['manage_cash']


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(write_only=True)

    def validate_email(self, value):
        return value.strip().lower()


class ChangePasswordSerializer(serializers.Serializer):
    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=8)

    def validate_new_password(self, value):
        user = self.context.get('user')
        validate_password(value, user=user)
        return value


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate_email(self, value):
        return value.strip().lower()


class PasswordResetValidateSerializer(serializers.Serializer):
    uid = serializers.CharField()
    token = serializers.CharField()


class RefreshTokenBodySerializer(serializers.Serializer):
    """Logout and refresh take the refresh token from the cookie; a body may also carry it."""

    refresh = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)


class PasswordLinkSerializer(serializers.Serializer):
    """The two halves of an emailed set-password or reset link."""

    uid = serializers.CharField()
    token = serializers.CharField()


class PasswordResetConfirmSerializer(PasswordLinkSerializer):
    new_password = serializers.CharField(write_only=True, min_length=8)

    def validate_new_password(self, value):
        user = self.context.get('user')
        validate_password(value, user=user)
        return value


class AdminCreateUserSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=150)
    last_name = serializers.CharField(max_length=150)
    email = serializers.EmailField()
    department_id = serializers.UUIDField(required=False, allow_null=True)
    unit_id = serializers.UUIDField(required=False, allow_null=True)
    team_id = serializers.UUIDField(required=False, allow_null=True)
    role_id = serializers.UUIDField(required=False, allow_null=True)

    def validate_first_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('first_name cannot be blank.')
        return value

    def validate_last_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('last_name cannot be blank.')
        return value

    def validate_email(self, value):
        value = value.strip().lower()
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return value

    def validate_department_id(self, value):
        if value is None:
            return None
        if not Department.objects.filter(id=value).exists():
            raise serializers.ValidationError('Department not found.')
        return value

    def validate_unit_id(self, value):
        if value is None:
            return None
        if not Unit.objects.filter(id=value).exists():
            raise serializers.ValidationError('Unit not found.')
        return value

    def validate_team_id(self, value):
        if value is None:
            return None
        if not Team.objects.filter(id=value).exists():
            raise serializers.ValidationError('Team not found.')
        return value

    def validate_role_id(self, value):
        if value is None:
            return None
        if not Role.objects.filter(id=value).exists():
            raise serializers.ValidationError('Role not found.')
        return value


class UpdateAdminUserSerializer(serializers.Serializer):
    """A partial update: a field that is not sent is left as it is."""

    first_name = serializers.CharField(max_length=150, required=False)
    last_name = serializers.CharField(max_length=150, required=False)
    email = serializers.EmailField(required=False)
    department_id = serializers.UUIDField(allow_null=True, required=False)
    unit_id = serializers.UUIDField(allow_null=True, required=False)
    team_id = serializers.UUIDField(allow_null=True, required=False)
    role_id = serializers.UUIDField(allow_null=True, required=False)
    is_active = serializers.BooleanField(required=False)
    send_reset_link = serializers.BooleanField(required=False)

    def validate_first_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('first_name cannot be blank.')
        return value

    def validate_last_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('last_name cannot be blank.')
        return value

    def validate_email(self, value):
        value = value.strip().lower()
        user_id = self.context.get('user_id')
        qs = User.objects.filter(email__iexact=value)
        if user_id:
            qs = qs.exclude(id=user_id)
        if qs.exists():
            raise serializers.ValidationError('A user with this email already exists.')
        return value

    def validate_department_id(self, value):
        if value is None:
            return None
        if not Department.objects.filter(id=value).exists():
            raise serializers.ValidationError('Department not found.')
        return value

    def validate_unit_id(self, value):
        if value is None:
            return None
        if not Unit.objects.filter(id=value).exists():
            raise serializers.ValidationError('Unit not found.')
        return value

    def validate_team_id(self, value):
        if value is None:
            return None
        if not Team.objects.filter(id=value).exists():
            raise serializers.ValidationError('Team not found.')
        return value

    def validate_role_id(self, value):
        if value is None:
            return None
        if not Role.objects.filter(id=value).exists():
            raise serializers.ValidationError('Role not found.')
        return value


class ProfilePhotoUploadUrlSerializer(serializers.Serializer):
    content_type = serializers.ChoiceField(choices=['image/jpeg', 'image/png', 'image/webp'])
    size = serializers.IntegerField(min_value=1)

    def validate_size(self, value):
        from accounts.s3 import PROFILE_PHOTO_MAX_SIZE

        if value > PROFILE_PHOTO_MAX_SIZE:
            raise serializers.ValidationError('A profile picture can be up to 5 MB.')
        return value


class ProfilePhotoSerializer(serializers.Serializer):
    avatar_url = serializers.URLField(max_length=600)
