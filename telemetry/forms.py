from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import Flight, Platform, Sensor, ThresholdRule, User


class BootstrapFormMixin:
    """Adds Bootstrap 5 classes to every widget."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            w = field.widget
            if isinstance(w, (forms.CheckboxInput,)):
                w.attrs.setdefault("class", "form-check-input")
            elif isinstance(w, (forms.Select, forms.SelectMultiple)):
                w.attrs.setdefault("class", "form-select")
            elif isinstance(w, forms.ClearableFileInput):
                w.attrs.setdefault("class", "form-control")
            else:
                w.attrs.setdefault("class", "form-control")


class RegisterForm(BootstrapFormMixin, UserCreationForm):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)
    email = forms.EmailField()

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "email", "organization", "role")

    def clean_role(self):
        # Self-registration cannot create administrators.
        role = self.cleaned_data["role"]
        return User.Role.ANALYST if role == User.Role.ADMIN else role


class ProfileForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ("first_name", "last_name", "email", "organization")


class PlatformForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Platform
        fields = ("name", "platform_type", "manufacturer", "model_name", "description")
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}


class SensorForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Sensor
        fields = ("name", "display_name", "unit", "description")


class FlightForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Flight
        fields = ("platform", "title", "start_time", "end_time", "location", "status", "notes")
        widgets = {
            "start_time": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "end_time": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["platform"].queryset = Platform.objects.filter(owner=user)
        self.fields["start_time"].input_formats = ["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"]
        self.fields["end_time"].input_formats = self.fields["start_time"].input_formats

    def clean(self):
        cleaned = super().clean()
        start, end = cleaned.get("start_time"), cleaned.get("end_time")
        if start and end and end < start:
            self.add_error("end_time", "End time must be after the start time.")
        return cleaned


class TelemetryUploadForm(BootstrapFormMixin, forms.Form):
    FORMAT_CHOICES = (("auto", "Detect from file extension"), ("csv", "CSV (wide format)"), ("ulg", "PX4 ULog (.ulg)"))
    file = forms.FileField(help_text="CSV with a timestamp column + numeric columns, or a PX4 .ulg log.")
    file_format = forms.ChoiceField(choices=FORMAT_CHOICES, initial="auto")
    max_rate_hz = forms.FloatField(
        required=False, initial=5, min_value=0.1, max_value=1000, label="Max sample rate (Hz)",
        help_text="Down-sample high-rate data on import to keep the database small. Leave empty to keep all samples.",
    )

    def clean(self):
        cleaned = super().clean()
        f = cleaned.get("file")
        fmt = cleaned.get("file_format")
        if f and fmt == "auto":
            name = f.name.lower()
            if name.endswith(".ulg") or name.endswith(".ulog"):
                cleaned["file_format"] = "ulg"
            elif name.endswith(".csv") or name.endswith(".txt") or name.endswith(".tsv"):
                cleaned["file_format"] = "csv"
            else:
                self.add_error("file_format", "Could not detect the format – please choose it explicitly.")
        return cleaned


class ThresholdRuleForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = ThresholdRule
        fields = ("platform", "sensor_name", "min_value", "max_value", "severity", "is_active")

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["platform"].queryset = Platform.objects.filter(owner=user)
        self.fields["platform"].required = False
        names = (
            Sensor.objects.filter(platform__owner=user).values_list("name", flat=True).distinct().order_by("name")
            if user else []
        )
        self.fields["sensor_name"].widget.attrs["list"] = "sensor-names"
        self.sensor_name_options = list(names)

    def clean(self):
        cleaned = super().clean()
        lo, hi = cleaned.get("min_value"), cleaned.get("max_value")
        if lo is None and hi is None:
            raise forms.ValidationError("Provide at least a minimum or a maximum value.")
        if lo is not None and hi is not None and lo >= hi:
            raise forms.ValidationError("Minimum must be lower than maximum.")
        return cleaned


class FlightFilterForm(forms.Form):
    platform = forms.ModelChoiceField(queryset=Platform.objects.none(), required=False, empty_label="All platforms")
    status = forms.ChoiceField(choices=(("", "Any status"),) + tuple(Flight.Status.choices), required=False)
    date_from = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    q = forms.CharField(required=False, label="Search")

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        if user is not None:
            self.fields["platform"].queryset = Platform.objects.filter(owner=user)
        for name, f in self.fields.items():
            f.widget.attrs["class"] = "form-select form-select-sm" if isinstance(f.widget, forms.Select) else "form-control form-control-sm"
