"""Query SOQL Design Request dan pembersihan record dari REST API. Fungsi murni."""
from datetime import datetime, timedelta, timezone

from pydantic import TypeAdapter

# Field yang ditarik. Urutan tidak penting; payload staging menyimpan semuanya.
FIELDS = (
    "Id", "Name", "Request_Key__c", "PJ_No__c", "History_No__c",
    "Project__r.Name", "Project__r.Account__r.Name", "RecordType.DeveloperName",
    "Brand__c", "Classification__c", "Subject__c", "Application_Date__c",
    "Outsource_Deadline__c", "Design_Department__c", "Design_Person__r.Name",
    "Calc_Sheet_Type__c", "Drawing_Category__c", "Data_Transfer__c",
    "Hours_Planned__c", "Hours_Estimated__c", "Outsource_Rep__r.Email",
    "Outsource_Status__c", "Design_Approval_Phase__c", "Phase__c",
    "Design_Completion_Date__c", "Is_Outsourced__c", "SystemModstamp",
)

# Query incremental mundur sedikit dari watermark: record yang tersimpan hampir bersamaan
# bisa terlihat terlambat. Record yang terambil dua kali diabaikan saat upsert.
WATERMARK_OVERLAP = timedelta(minutes=2)

_DATETIME = TypeAdapter(datetime)


def soql_datetime(value: datetime) -> str:
    """Literal datetime SOQL: UTC, tanpa tanda kutip, mis. 2026-12-03T05:28:00Z."""
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_query(since: datetime | None) -> str:
    """Semua Design Request outsourced; bila since diisi, hanya yang berubah sesudahnya."""
    soql = f"SELECT {', '.join(FIELDS)} FROM Design_Request__c WHERE Is_Outsourced__c = true"
    if since is not None:
        soql += f" AND SystemModstamp > {soql_datetime(since - WATERMARK_OVERLAP)}"
    return soql + " ORDER BY SystemModstamp"


def clean_record(record: dict) -> dict:
    """Buang objek attributes di semua tingkat (record dan relasinya)."""
    return {
        key: clean_record(value) if isinstance(value, dict) else value
        for key, value in record.items()
        if key != "attributes"
    }


def parse_datetime(value: str) -> datetime:
    """SystemModstamp REST berbentuk 2026-12-03T05:30:12.000+0000."""
    return _DATETIME.validate_python(value)
