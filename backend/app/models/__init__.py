from app.models.entities import (
    AgendaItem,
    UserAgendaTemplatePreference,
    UserDashboardPreference,
    RetentionProposal,
    TenantRetentionPolicy,
    TenantDataExport,
    FinanceArchiveExport,
    AppUser,
    AttendanceFine,
    FineTariffGroup,
    TodoFine,
    TodoFineRule,
    TodoFineRuleParticipant,
    TodoFineRuleRate,
    TodoFineRuleRole,
    TodoFineRuleTaskPackage,
    AccountToken,
    NotificationPreference,
    InboxItem,
    Notification,
    FineTariff,
    CycleConfig,
    DocumentExport,
    DocumentRegistry,
    IdentityVerificationRequest,
    NonprofitApplication,
    NonprofitDraft,
    NonprofitConfirmation,
    DocumentAsset,
    DocumentBrand,
    DocumentBrandRevision,
    TenantOrganizationDetails,
    DocumentComponent,
    DocumentTemplate,
    DocumentTemplateAssignment,
    DocumentTemplateRevision,
    FinanceBook,
    FinanceVatRate,
    FinanceAccount,
    FinanceReceipt,
    FinanceTransaction,
    FiscalYear,
    LedgerAccount,
    TenantFinanceSettings,
    LedgerEntry,
    LedgerEntryTemplate,
    FinanceAsset,
    FinanceAssetDepreciation,
    LedgerLine,
    ElementDefinition,
    ElementType,
    Event,
    EventCategory,
    EventCycle,
    Feature,
    GalleryImage,
    GroupEntity,
    Leader,
    ListDefinition,
    ListColumn,
    ListEntry,
    Participant,
    Plan,
    PlanFeature,
    PlatformAdmin,
    PlatformAdminApproval,
    PlatformAdminRoleAssignment,
    Protocol,
    ProtocolDisplaySnapshot,
    ProtocolElement,
    ProtocolElementBlock,
    ProtocolImage,
    ProtocolText,
    ProtocolSearchDoc,
    ProtocolTodo,
    ProtocolTodoAssignee,
    ProtocolTodoFile,
    RenderType,
    Permission,
    TenantRole,
    Circle,
    CircleMember,
    EventAttendance,
    EventAttendanceReason,
    EventRsvpToken,
    PersonContact,
    PersonContactChange,
    ListAssignment,
    TenantRolePermission,
    UserRole,
    StoragePackage,
    StoredFile,
    SubmissionAssignment,
    SubmissionManualElement,
    SubmissionLink,
    SubmissionUpload,
    SubmissionAccessToken,
    ResourceAssignment,
    ContextVisibility,
    SubmissionUploadFile,
    SubmissionDisplayDateNotice,
    SubmissionUploadLog,
    PlatformNotificationSettings,
    SystemAlertState,
    SystemErrorLog,
    SystemHealthEvent,
    SystemJobRun,
    SystemRuntimeMetric,
    SystemJobStatus,
    TableSnapshot,
    TaskPackage,
    TaskPackageCycle,
    TaskPackageItem,
    Template,
    TemplateElement,
    TemplateElementBlock,
    TemplateParticipant,
    Tenant,
    TenantDomain,
    TenantTrust,
    TenantFeature,
    TenantStoragePackage,
    PackageRequest,
    TodoStatus,
    UserProtocolAccess,
    UserProtocolScroll,
    UserMfaFactor,
    UserTemplateAccess,
)

__all__ = [
    "AppUser",
    "AttendanceFine",
    "FineTariffGroup",
    "TodoFine",
    "TodoFineRule",
    "TodoFineRuleParticipant",
    "TodoFineRuleRate",
    "TodoFineRuleRole",
    "TodoFineRuleTaskPackage",
    "AccountToken",
    "SubmissionAccessToken",
    "ResourceAssignment",
    "ContextVisibility",
    "NotificationPreference",
    "InboxItem",
    "Notification",
    "FineTariff",
    "CycleConfig",
    "DocumentExport",
    "DocumentRegistry",
    "IdentityVerificationRequest",
    "NonprofitApplication",
    "NonprofitDraft",
    "NonprofitConfirmation",
    "DocumentAsset",
    "DocumentBrand",
    "DocumentBrandRevision",
    "TenantOrganizationDetails",
    "DocumentComponent",
    "DocumentTemplate",
    "DocumentTemplateAssignment",
    "DocumentTemplateRevision",
    "FinanceBook",
    "FinanceVatRate",
    "FinanceAccount",
    "FinanceAsset",
    "FinanceAssetDepreciation",
    "FinanceReceipt",
    "FinanceTransaction",
    "FiscalYear",
    "LedgerAccount",
    "TenantFinanceSettings",
    "LedgerEntry",
    "LedgerEntryTemplate",
    "LedgerLine",
    "ElementDefinition",
    "ElementType",
    "Event",
    "EventCategory",
    "EventCycle",
    "Feature",
    "GalleryImage",
    "GroupEntity",
    "Leader",
    "ListDefinition",
    "ListColumn",
    "ListEntry",
    "Participant",
    "Plan",
    "PlanFeature",
    "PlatformAdmin",
    "PlatformAdminApproval",
    "PlatformAdminRoleAssignment",
    "Protocol",
    "ProtocolDisplaySnapshot",
    "ProtocolElement",
    "ProtocolElementBlock",
    "ProtocolImage",
    "ProtocolText",
    "ProtocolSearchDoc",
    "ProtocolTodo",
    "ProtocolTodoAssignee",
    "ProtocolTodoFile",
    "AgendaItem",
    "UserAgendaTemplatePreference",
    "UserDashboardPreference",
    "RenderType",
    "Permission",
    "TenantRole",
    "Circle",
    "CircleMember",
    "EventAttendance",
    "EventAttendanceReason",
    "EventRsvpToken",
    "PersonContact",
    "PersonContactChange",
    "ListAssignment",
    "TenantRolePermission",
    "UserRole",
    "StoragePackage",
    "StoredFile",
    "SubmissionAssignment",
    "SubmissionManualElement",
    "SubmissionLink",
    "SubmissionUpload",
    "SubmissionDisplayDateNotice",
    "SubmissionUploadLog",
    "SubmissionUploadFile",
    "PlatformNotificationSettings",
    "SystemAlertState",
    "SystemErrorLog",
    "SystemHealthEvent",
    "SystemJobRun",
    "SystemRuntimeMetric",
    "SystemJobStatus",
    "TableSnapshot",
    "TaskPackage",
    "TaskPackageCycle",
    "TaskPackageItem",
    "Template",
    "TemplateElement",
    "TemplateElementBlock",
    "TemplateParticipant",
    "Tenant",
    "TenantDomain",
    "TenantTrust",
    "TenantFeature",
    "RetentionProposal",
    "TenantDataExport",
    "FinanceArchiveExport",
    "TenantRetentionPolicy",
    "TenantStoragePackage",
    "PackageRequest",
    "TodoStatus",
    "UserProtocolAccess",
    "UserProtocolScroll",
    "UserMfaFactor",
    "UserTemplateAccess",
]

from app.models.storage_entities import (  # noqa: E402 - eigene Datei, siehe Migration 0113/0114
    MaintenanceEvent,
    MaintenanceWindow,
    StorageChangeOutbox,
    StorageGeneration,
    StorageMigration,
    StorageMigrationEvent,
    StorageMigrationObject,
    StorageObject,
    StorageProfile,
    StorageState,
)

__all__ += [
    "MaintenanceEvent",
    "MaintenanceWindow",
    "StorageChangeOutbox",
    "StorageGeneration",
    "StorageMigration",
    "StorageMigrationEvent",
    "StorageMigrationObject",
    "StorageObject",
    "StorageProfile",
    "StorageState",
]

from app.models.legal_entities import DpaVersion, LegalNoticeAck, PrivacyBreach, PrivacyBreachTenant, Subprocessor, SubprocessorListState, SubprocessorNoticeRecord, TenantDpaAcceptance  # noqa: E402 - Migration 0331, 0332, 0430, 0431, 0545
from app.models.auth_security_entities import (  # noqa: E402 - Migration 0206, 0282, 2160
    AuthBlockHistory,
    AuthEvent,
    AuthKnownDevice,
    AuthSession,
    AuthSourceBlock,
    SecurityIncident,
    SecurityIncidentActivity,
)

__all__ += ["AuthBlockHistory", "AuthEvent", "AuthKnownDevice", "AuthSession", "AuthSourceBlock", "SecurityIncident", "SecurityIncidentActivity"]

from app.models.backup_entities import (  # noqa: E402 - eigene Datei, siehe Migration 0115
    BackupContent,
    BackupEvent,
    BackupJob,
    BackupPoolArchive,
    BackupRestoreJob,
    BackupSet,
    BackupSettings,
    BackupTarget,
)

__all__ += [
    "BackupContent",
    "BackupEvent",
    "BackupJob",
    "BackupPoolArchive",
    "BackupRestoreJob",
    "BackupSet",
    "BackupSettings",
    "BackupTarget",
]

from app.models.document_entities import (  # noqa: E402 - eigene Datei, siehe Migration 0115
    Document,
    DocumentExtraction,
    DocumentFile,
    DocumentJob,
    DocumentRenderJob,
    DocumentVersion,
)

__all__ += [
    "Document",
    "DocumentExtraction",
    "DocumentFile",
    "DocumentJob",
    "DocumentRenderJob",
    "DocumentVersion",
]

from app.models.cashflow_entities import (  # noqa: E402 - eigene Datei, siehe Migration 0127
    CashflowCost,
    TenantCharge,
)

__all__ += [
    "CashflowCost",
    "TenantCharge",
]

# Papierkorb-Hook (do_orm_execute) für jede Session registrieren, auch ohne app.core.db.
from app.core import trash_scope as _trash_scope  # noqa: E402,F401

from app.models.import_entities import (  # noqa: E402 - eigene Datei, siehe Migration 0230/0281
    ImportConnection,
    ImportItem,
    ImportJob,
)

__all__ += ["ImportConnection", "ImportItem", "ImportJob"]

from app.models.upload_history_entities import (  # noqa: E402 - eigene Datei, siehe Migration 0250
    CameraSerialBackfill,
    CaptureChangeBatch,
    CaptureChangeItem,
    UploadJob,
    UploadJobItem,
)

__all__ += ["CameraSerialBackfill", "CaptureChangeBatch", "CaptureChangeItem", "UploadJob", "UploadJobItem"]

from app.models.place_entities import (  # noqa: E402 - eigene Datei, siehe Migration 0260
    GeoPlace,
    PhotoLocation,
    PlaceChangeBatch,
    PlaceChangeItem,
)

__all__ += ["GeoPlace", "PhotoLocation", "PlaceChangeBatch", "PlaceChangeItem"]

from app.models.collaboration_entities import (  # noqa: E402 - eigene Datei, siehe Migrationen 0283/0284
    ProtocolChangeLog,
    ProtocolRevision,
    ProtocolWriter,
)

__all__ += ["ProtocolChangeLog", "ProtocolRevision", "ProtocolWriter"]

from app.models.connection_entities import (  # noqa: E402 - eigene Datei, siehe Migration 0300
    IntegrationConflict,
    IntegrationConnection,
    IntegrationEventLink,
    IntegrationPersonLink,
    IntegrationSource,
    IntegrationSyncRun,
    PhotoTimeMarkerLink,
    TimeMarker,
)

__all__ += ["IntegrationConflict", "IntegrationConnection", "IntegrationEventLink", "IntegrationPersonLink", "IntegrationSource", "IntegrationSyncRun", "PhotoTimeMarkerLink", "TimeMarker"]

from app.models.video_entities import LiveClipJob, LivePairCheck, VideoAsset  # noqa: E402 - eigene Datei, siehe Migration 0337/0400/0670

__all__ += ["LiveClipJob", "LivePairCheck", "VideoAsset"]

from app.models.hitobito_event_entities import HitobitoEventLink, HitobitoEventRule, HitobitoEventSync  # noqa: E402 - Anlässe aus hitobito, Migration 0650

__all__ += ["HitobitoEventLink", "HitobitoEventRule", "HitobitoEventSync"]

from app.models.claude_access_entities import (  # noqa: E402 - Claude-Zugriff, Migration 0338
    ClaudeAccessLog,
    ClaudeAccessPlatform,
    ClaudeAccessTenant,
    ClaudeAccessUser,
    ClaudeConnection,
    ClaudeConnectionToken,
    ClaudeOriginalLink,
)

__all__ += ["ClaudeAccessLog", "ClaudeAccessPlatform", "ClaudeAccessTenant", "ClaudeAccessUser", "ClaudeConnection", "ClaudeConnectionToken", "ClaudeOriginalLink"]

from app.models.assistant_entities import (  # noqa: E402 - KI-Assistent A1 (1170), B1 (1600)
    AssistantCheck, AssistantConversation, AssistantCreditHold, AssistantCreditPackage, AssistantHelpDay, AssistantMessage, AssistantPlatform,
    AssistantPlatformMonth, AssistantQuestion, AssistantTenant, AssistantUsageMonth, TenantAssistantCreditPackage,
)

__all__ += ["AssistantCheck", "AssistantConversation", "AssistantCreditPackage", "AssistantMessage", "TenantAssistantCreditPackage", "AssistantCreditHold",
            "AssistantHelpDay", "AssistantPlatform", "AssistantPlatformMonth", "AssistantQuestion", "AssistantTenant", "AssistantUsageMonth"]

from app.models.caldav_entities import CalDavConnection, CalDavProfileTicket  # noqa: E402 - Pendenzen in Kalender-Apps, Migration 0350
from app.models.setup_entities import SetupPerson, SetupStepState  # noqa: E402 - Einrichtungs-Assistent, Migration 0510

__all__ += ["CalDavConnection", "CalDavProfileTicket"]

from app.models.admin_entities import JobTrigger, SystemErrorGroup, TenantAdminNote  # noqa: E402 - Admin-Handaktionen, Migrationen 0440-0442

__all__ += ["JobTrigger", "SystemErrorGroup", "TenantAdminNote"]
__all__ += ["SetupPerson", "SetupStepState"]


from app.models.partner_entities import BusinessPartner, BusinessPartnerExternalLink, BusinessPartnerRole, PartnerPayerLink  # noqa: E402 - Geschäftspartner, Migration 1960/2020

__all__ += ["BusinessPartner", "BusinessPartnerExternalLink", "BusinessPartnerRole", "PartnerPayerLink"]


from app.models.project_entities import Project, ProjectType  # noqa: E402 - Projekt-Kern, Migration 2000_project_core
from app.models.supplier_invoice_entities import SupplierInvoice, SupplierInvoiceLine, SupplierInvoicePayment  # noqa: E402 - Lieferantenrechnungen, Migration 2100

__all__ += ["Project", "ProjectType"]


from app.models.time_entities import ActivityRate, ActivityType, TimeEntry, TimePeriodLock, TimeSettings  # noqa: E402 - Zeiterfassung, Migration 2010_time_tracking

__all__ += ["ActivityRate", "ActivityType", "TimeEntry", "TimePeriodLock", "TimeSettings"]


from app.models.billing_entities import BillingItem, ProjectCharge  # noqa: E402 - Verrechnung, Migration 2390_project_billing

__all__ += ["BillingItem", "ProjectCharge"]


from app.models.import_batch_entities import ImportBatch, ImportBatchChange  # noqa: E402 - Import-Stapel, Migration 2090_event_import_batch

__all__ += ["ImportBatch", "ImportBatchChange"]


from app.models.meeting_dispatch_entities import MeetingDispatch, MeetingDispatchRecipient  # noqa: E402 - Versand Einladung/Protokoll, Migration 2270

__all__ += ["MeetingDispatch", "MeetingDispatchRecipient"]
from app.models.finance_archive_entities import FinanceArchiveBatch, FinanceArchiveEntry  # noqa: E402 - Finanz-Archiv (1.19 B0), Migration finance_archive

__all__ += ["FinanceArchiveBatch", "FinanceArchiveEntry"]
from app.models.domain_event_entities import DomainEvent, DomainEventDelivery  # noqa: E402 - Ereignis-Outbox (1.20 K12), Migration 3000

__all__ += ["DomainEvent", "DomainEventDelivery"]
from app.models.approval_entities import ApprovalRequest, ApprovalRequestEntry  # noqa: E402 - Anfrage mit Entscheid (1.20 K12), Migration 3030

__all__ += ["ApprovalRequest", "ApprovalRequestEntry"]
from app.models.expense_entities import ExpenseClaim, ExpenseClaimFile, ExpenseClaimLine, ExpenseLinkToken  # noqa: E402 - Auslagen (1.20 K13), Migrationen 3040, 3050

__all__ += ["ExpenseClaim", "ExpenseClaimFile", "ExpenseClaimLine", "ExpenseLinkToken"]
