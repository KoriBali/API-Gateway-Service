"""Isi request Gateway dari payload Design Request Salesforce. Fungsi murni, tanpa DB.

Picklist dibaca dengan API name. Nilai yang tidak dikenal ditolak, bukan ditebak.
"""
from dataclasses import dataclass, field
from datetime import date

from app.database.models.drawing import DrawingType
from app.database.models.intake import BrandLine, DesignType, RequestClassification

BRANDS = {"YS": BrandLine.ys, "YP": BrandLine.yp}
CLASSIFICATIONS = {"New": RequestClassification.new, "Change": RequestClassification.change}
DRAWING_CATEGORIES = {
    "Meeting_Drawing": DrawingType.meeting,
    "Approval_Drawing": DrawingType.approval,
    "Order_Drawing": DrawingType.order,
}
CAD_FORMATS = ("DWG", "DXF")
RECORD_TYPES = ("Design", "Manufacturing_Drawing")

# Field request dan shared details yang diisi dari Salesforce. Di Gateway field ini
# hanya dibaca untuk request asal Salesforce, supaya tidak tertimpa sync berikutnya.
REQUEST_FIELDS = (
    "project_id", "request_no", "pj_no", "history_no", "external_ref", "design_type",
    "request_classification", "subject", "request_date", "due_date", "requesting_department_name",
)
SHARED_FIELDS = ("drawing_type", "cad_format", "is_cad_data_requested")


class MappingError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class IntakeValues:
    request: dict
    shared: dict
    warnings: list[str] = field(default_factory=list)


def brand_of(payload: dict) -> BrandLine | None:
    return BRANDS.get(payload.get("Brand__c"))


def calc_sheet_types(payload: dict) -> list[str]:
    """Multi-select picklist datang sebagai teks dipisah ';'."""
    value = payload.get("Calc_Sheet_Type__c") or ""
    return [part for part in value.split(";") if part]


def warnings_of(payload: dict) -> list[str]:
    """Hal yang perlu diketahui pengguna Gateway, tanpa menghalangi request dibuat."""
    if "Foundation" in calc_sheet_types(payload):
        # Calculation Service belum menghitung pondasi.
        return ["foundation_requested"]
    return []


def _record_type(payload: dict) -> str | None:
    record_type = payload.get("RecordType")
    return record_type.get("DeveloperName") if isinstance(record_type, dict) else None


def _unknown(field_name: str, value) -> MappingError:
    return MappingError("unknown_value", f"{field_name} has an unknown value: {value!r}")


def _design_type(payload: dict) -> tuple[DesignType, DrawingType | None]:
    record_type = _record_type(payload)
    if record_type not in RECORD_TYPES:
        raise _unknown("RecordType.DeveloperName", record_type)
    if record_type == "Manufacturing_Drawing":
        return DesignType.drawing, DrawingType.manufacturer

    category = payload.get("Drawing_Category__c")
    drawing_type = None
    if category is not None:
        drawing_type = DRAWING_CATEGORIES.get(category)
        if drawing_type is None:
            raise _unknown("Drawing_Category__c", category)
    has_calc = bool(calc_sheet_types(payload))
    has_drawing = drawing_type is not None
    if has_calc and has_drawing:
        return DesignType.drawing_calculation, drawing_type
    if has_calc:
        return DesignType.calculation, None
    if has_drawing:
        return DesignType.drawing, drawing_type
    raise MappingError(
        "design_type_undetermined",
        "Calc_Sheet_Type__c and Drawing_Category__c are both empty",
    )


def map_intake(payload: dict) -> IntakeValues:
    """Isian request dan shared details. MappingError bila isian wajib kosong atau tidak dikenal."""
    required = ("Brand__c", "PJ_No__c", "History_No__c", "Application_Date__c",
                "Design_Department__c", "Classification__c")
    missing = [name for name in required if not payload.get(name)]
    if missing:
        raise MappingError("missing_fields", "Empty in Salesforce: " + ", ".join(missing))

    if brand_of(payload) is None:
        raise _unknown("Brand__c", payload["Brand__c"])
    classification = CLASSIFICATIONS.get(payload["Classification__c"])
    if classification is None:
        raise _unknown("Classification__c", payload["Classification__c"])
    cad_format = payload.get("Data_Transfer__c")
    if cad_format is not None and cad_format not in CAD_FORMATS:
        raise _unknown("Data_Transfer__c", cad_format)
    design_type, drawing_type = _design_type(payload)

    # Tanggal Salesforce bertipe Date murni (tahun-bulan-hari), disimpan tanpa konversi zona waktu.
    request_date = date.fromisoformat(payload["Application_Date__c"])
    deadline = payload.get("Outsource_Deadline__c")
    due_date = date.fromisoformat(deadline) if deadline else None
    if due_date is not None and due_date < request_date:
        raise MappingError("due_before_request_date",
                           "Outsource_Deadline__c is earlier than Application_Date__c")

    pj_no, history_no = payload["PJ_No__c"], payload["History_No__c"]
    return IntakeValues(
        request={
            "request_no": f"{pj_no}-{history_no}",
            "pj_no": pj_no,
            "history_no": history_no,
            "external_ref": payload.get("Request_Key__c"),
            "design_type": design_type,
            "request_classification": classification,
            "subject": payload.get("Subject__c"),
            "request_date": request_date,
            "due_date": due_date,
            "requesting_department_name": payload["Design_Department__c"],
        },
        shared={
            "drawing_type": drawing_type,
            "cad_format": cad_format,
            "is_cad_data_requested": cad_format is not None,
        },
        warnings=warnings_of(payload),
    )
