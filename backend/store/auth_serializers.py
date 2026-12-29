from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers


class VerifyEmailSerializer(serializers.Serializer):
    token = serializers.CharField()


class ResendVerificationSerializer(serializers.Serializer):
    email = serializers.EmailField()


class PasswordResetRequestSerializer(serializers.Serializer):
    email = serializers.EmailField()
    # Where to go back to afterwards. The view keeps it only if it is the
    # address of an invitation; anything else is dropped, not refused.
    next = serializers.CharField(required=False, allow_blank=True, trim_whitespace=False)


class PasswordResetConfirmSerializer(serializers.Serializer):
    token = serializers.CharField()
    new_password = serializers.CharField(write_only=True, min_length=8)

    def validate_new_password(self, value):
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=8)

    def validate_new_password(self, value):
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'first_name', 'last_name']


#: One sentence for «that address has an account», wherever it is found out:
#: by the form, or by the database when two requests arrive together.
EMAIL_TAKEN = 'Este correo ya está registrado.'


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, required=True)
    password_confirm = serializers.CharField(write_only=True, required=True)

    class Meta:
        model = User
        fields = ['username', 'email', 'first_name', 'last_name', 'password', 'password_confirm']
        # SEC-AUTH-01. An account is verified and recovered through its address:
        # without one it could do neither (and the view read it unconditionally).
        extra_kwargs = {'email': {'required': True, 'allow_blank': False}}

    def validate_email(self, value):
        normalized = value.lower().strip()
        # REGISTER-RACE-01. Plain letters only. «ınfo@tienda.com» and
        # «ana@gmaıl.com» pass for an address and read like another one; the
        # database compares addresses with UPPER(), where «ı» IS «I». Whoever
        # registered the look-alike first left the real owner unable to
        # register, with their recovery mail going to the look-alike.
        if not normalized.isascii():
            raise serializers.ValidationError(
                'Escribe el correo sin tildes ni caracteres especiales.'
            )
        if User.objects.filter(email__iexact=normalized).exists():
            raise serializers.ValidationError(EMAIL_TAKEN)
        return normalized

    def validate(self, attrs):
        if attrs['password'] != attrs['password_confirm']:
            raise serializers.ValidationError({'password_confirm': 'Los passwords no coinciden.'})
        try:
            validate_password(attrs['password'])
        except DjangoValidationError as exc:
            raise serializers.ValidationError({'password': list(exc.messages)})
        return attrs

    def create(self, validated_data):
        validated_data.pop('password_confirm', None)
        password = validated_data.pop('password')
        validated_data['email'] = validated_data.get('email', '').lower().strip()
        user = User(**validated_data)
        user.set_password(password)
        user.save()
        return user
