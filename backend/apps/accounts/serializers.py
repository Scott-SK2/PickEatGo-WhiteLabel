"""accounts/serializers.py"""
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer
from .models import User


class RegisterSerializer(serializers.ModelSerializer):
    password  = serializers.CharField(write_only=True, min_length=8, error_messages={
        "min_length": "Le mot de passe doit contenir au moins 8 caractères.", "blank": "Choisissez un mot de passe.", "required": "Choisissez un mot de passe."})
    password2 = serializers.CharField(write_only=True, error_messages={"blank": "Confirmez votre mot de passe.", "required": "Confirmez votre mot de passe."})

    class Meta:
        model  = User
        fields = ["email","first_name","last_name","phone","phone_visible","role","password","password2"]
        # Messages lisibles par un client : les messages par défaut (« Un objet Utilisateur avec ce champ email existe déjà »,
        # « Ce champ ne peut être vide ») ne disent ni quel champ est en cause ni quoi faire.
        extra_kwargs = {
            "role":          {"default": User.CLIENT},
            "email":         {"validators": [], "error_messages": {"invalid": "Cette adresse e-mail n'est pas valide.", "blank": "Indiquez votre adresse e-mail.", "required": "Indiquez votre adresse e-mail."}},
            "first_name":    {"error_messages": {"blank": "Indiquez votre prénom.", "required": "Indiquez votre prénom."}},
            "last_name":     {"error_messages": {"blank": "Indiquez votre nom.", "required": "Indiquez votre nom."}},
            "phone":         {"required": True, "allow_blank": False, "error_messages": {"blank": "Indiquez votre numéro de téléphone.", "required": "Indiquez votre numéro de téléphone.",
                                                                    "max_length": "Ce numéro de téléphone est trop long (20 caractères maximum)."}},
            "phone_visible": {"required": False, "default": True},
        }

    def validate_email(self, value):
        if User.objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("Un compte existe déjà avec cette adresse e-mail. Connectez-vous, ou utilisez « Mot de passe oublié » si vous ne retrouvez plus votre mot de passe.")
        return value

    def validate_role(self, value):
        """Seuls client et restaurateur peuvent s'inscrire ; l'administration est attribuée en base."""
        if value not in (User.CLIENT, User.RESTAURATEUR):
            raise serializers.ValidationError("Rôle non autorisé à l'inscription.")
        from apps.tenant.context import is_single_mode
        if value == User.RESTAURATEUR and is_single_mode():
            raise serializers.ValidationError("Cette application n'accepte que des comptes clients.")
        return value

    def validate(self, data):
        if data["password"] != data.pop("password2"):
            raise serializers.ValidationError({"password2": "Les mots de passe ne correspondent pas."})
        return data

    def create(self, validated_data):
        return User.objects.create_user(**validated_data)


class UserSerializer(serializers.ModelSerializer):
    full_name = serializers.ReadOnlyField()

    class Meta:
        model  = User
        fields = ["id","email","first_name","last_name","full_name","phone","phone_visible",
                  "role","avatar","is_active","is_verified","is_flagged","created_at"]
        read_only_fields = ["id","is_verified","is_flagged","created_at"]
        extra_kwargs = {"email": {"validators": []}}      # unicité vérifiée ci-dessous, sans tenir compte de la casse et avec un message clair

    def validate_email(self, value):
        """Correction de l'adresse par l'éditeur (console) : elle reste unique, sans tenir compte de la casse."""
        value = (value or "").strip()
        others = User.objects.filter(email__iexact=value)
        if self.instance is not None:
            others = others.exclude(pk=self.instance.pk)
        if others.exists():
            raise serializers.ValidationError("Un autre compte utilise déjà cette adresse e-mail.")
        return value


class MeSerializer(UserSerializer):
    """Profil de l'utilisateur connecté : rôle, état du compte et e-mail ne se modifient pas soi-même."""
    class Meta(UserSerializer.Meta):
        read_only_fields = UserSerializer.Meta.read_only_fields + ["role", "is_active", "email"]


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["role"]      = user.role
        token["full_name"] = user.full_name
        token["email"]     = user.email
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        data["user"] = UserSerializer(self.user).data
        return data
