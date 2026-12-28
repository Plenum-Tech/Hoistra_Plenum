// The controller: one state object, methods split by domain and mixed in.
import { Controller } from './Controller.js';
import { setActingOrg, setActiveSpace } from '../api/client.js';
import { coreMethods } from './core.js';
import { complianceMethods } from './compliance.js';
import { vendorsMethods } from './vendors.js';
import { energyMethods } from './energy.js';
import { assetsConditionMethods } from './assetsCondition.js';
import { emailHistoryMethods } from './emailHistory.js';
import { maintenanceMethods } from './maintenance.js';
import { integrationsMethods } from './integrations.js';
import { renderValsMethods } from './renderVals.js';
import { routingMethods } from './routing.js';
import { scopeMethods, SCOPE0 } from './scope.js';
import { todayMethods } from './today.js';
import { ledgerMethods } from './ledger.js';
import { ctaMethods } from './actions.js';
import { portfoliosMethods } from './portfolios.js';
import { complianceLiveMethods } from './complianceLive.js';
import { homeLiveMethods } from './homeLive.js';
import { queueLiveMethods } from './queueLive.js';
import { cronMethods } from './crons.js';
import { cronsPageMethods } from './cronsPage.js';
import { memoriesPageMethods, memoriesPageVals } from './memoriesPage.js';
import { skillLabMethods } from './skillLabPage.js';
import { tracesPageMethods } from './tracesPage.js';
import { correctionMethods } from './corrections.js';
import { documentsRegisterMethods } from './documentsRegister.js';
import { vendorsLiveMethods } from './vendorsLive.js';
import { vendorsQueueMethods } from './vendorsQueue.js';
import { vendorsWriteMethods } from './vendorsWrite.js';
import { CB_DEFAULTS, chatBuildingMethods } from './chatBuilding.js';
import { CC_CASE_DEFAULTS, chatCaseMethods } from './chatCases.js';
import { buildingsLiveMethods } from './buildingsLive.js';
import { energyLiveMethods } from './energyLive.js';
import { assetsLiveMethods } from './assetsLive.js';
import { assetsVendorMethods } from './assetsVendor.js';
import { vendorAuditMethods } from './vendorAudit.js';
import { maintenanceLiveMethods } from './maintenanceLive.js';
import { graphLiveMethods } from './graphLive.js';
import { chatMethods } from './chat.js';
import { loadSession, saveSession } from './session.js';
import { guardLoaders, isRoleUser, viewOffLimits } from './accessRoles.js';
import { loadSessions, saveSessions, sessionsMethods } from './sessions.js';
import { spacesMethods } from './spacesLive.js';
import { FALLBACK_PRESETS, reportsMethods } from './reports.js';
import { loadHidden } from './reportCards.js';
import { buildingsCrudMethods } from './buildingsCrud.js';
import { DC_DEFAULTS, documentsCrudMethods } from './documentsCrud.js';
import { OX_DEFAULTS, orgExportMethods } from './orgExport.js';
import { DR_DEFAULTS, dataResetMethods } from './dataReset.js';
import { VDL_DEFAULTS, vendorDeleteMethods } from './vendorDelete.js';
import { buildingsGraphMethods } from './buildingsGraph.js';
import { buildingPropertyMethods } from './buildingProperty.js';
import { AUTH_DEFAULTS, authMethods, canAdmin } from './auth.js';
import { usersMethods } from './users.js';
import { auditMethods } from './auditTrail.js';
import { ingestionMethods } from './ingestion.js';
import { superAdminMethods } from './superAdmin.js';
import { usersLiveMethods } from './usersLive.js';
import { auditLiveMethods } from './auditLive.js';
import { ingestionLiveMethods } from './ingestionLive.js';
import { migrationMethods } from './migration.js';
import { superAdminLiveMethods } from './superAdminLive.js';
import { platformCostMethods } from './platformCost.js';
import { reportCardsAdminMethods } from './reportCardsAdmin.js';
import { choiceMethods } from './choiceCards.js';
import { supportMethods, SUPPORT_TOPICS } from './support.js';
import { instancesMethods, INSTANCE_KEYS, usesInstances, instanceReports, instanceShowsModule } from './instances.js';
import { vendorHoistMethods } from './vendorHoist.js';
import { vendorMasterMethods } from './vendorMaster.js';
import { hoistGraphMethods } from './hoistGraph.js';
import { vendorBuildingsMethods } from './vendorBuildings.js';
import { vendorAbnMethods } from './vendorAbn.js';
import { registerNumberMethods } from './registerNumbers.js';

export class HoistraLogic extends Controller {
  state = {
    ...AUTH_DEFAULTS,
    ...DC_DEFAULTS,
    ...OX_DEFAULTS,
    ...DR_DEFAULTS,
    // Delete vendor (logic/vendorDelete.js): the open dialog, and the vendors deleted from this tab.
    ...VDL_DEFAULTS,
    view: "home", module: null, answerKey: null, askedQuery: "",
    // Which instance the user view is set up for (logic/instances.js): null until one is
    // picked on the instance picker (view "instances") that follows sign-in.
    instance: null,
    // Hoist vendors (logic/vendorHoist.js): the conversation in the dock, the buildings
    // question's search, the per-browser record of hidden and prepared vendors (read on first
    // use), and the page's two disclosure toggles.
    vhFlow: null, vhAreaQ: "", vhLocal: null, vhShowHidden: false, vhAll: false,
    // A save in flight: from the dock's Hoist vendor, or from a row's Save (by its key).
    vhSaving: false, vhSavingKey: null,
    // The company's vendor list itself (logic/vendorMaster.js): null until read.
    vmRows: null, vmSource: null, vmError: "", vmLoading: false,
    // Vendor ↔ building assignments (logic/vendorBuildings.js) and the Buildings served tab's picker.
    vbRows: null, vbAvailable: null, vbError: "", vpAssignName: "", vpAssignBusy: false, vbBusyKey: null,
    // A vendor's ABN (logic/vendorAbn.js): null until read. And the certificate being looked up
    // on its register right now (complianceLive.js ccAutoCheck).
    regNumBy: null, regNumKinds: [], regNumAvailable: null, regNumEdit: null, regNumText: "", regNumBusy: null, regNumError: "",
    abnBy: null, abnAvailable: null, abnCanCheck: false, abnEdit: null, abnText: "", abnBusy: false, abnError: "", ccAutoId: null,
    // The Compliance Graph report (logic/hoistGraph.js): the building open under the overview,
    // and the area picked from its cell.
    hgBuilding: null, hgArea: null,
    query: "", queueOpen: false, paletteOpen: false, detail: null,
    chainOpen: true, toast: "", filter: "All", navOpen: false,
    // Custom reports (logic/reports.js): server-owned now (svc-operations-intelligence's
    // /api/reports) — reports[] holds each report with its cards and latest runs, as the
    // backend shaped them; reportKey is the card id on the page. The new-card menu's fields
    // (reportMenu..reportTime) stay local until Create is pressed. reportSelected is the
    // multi-select set the grid's bulk delete acts on.
    reportMenu: false, reportName: "", reportSrcId: null, reportCad: 1, reportKey: null, reportRunIdx: 0,
    reportDays: [1, 4], reportTime: "14:00",
    // reportsOwner is the account reports[] was read for — see rpLoad. Reports are personal,
    // and one tab sees more than one account, so the rows carry who they belong to.
    reports: [], reportsOwner: null, reportsLoading: false, reportsError: "", reportsLoadedAt: null,
    reportPresets: FALLBACK_PRESETS, reportSelected: [], rpArmed: null,
    // Which cards INSIDE a report the reader has put in the tray, and whether the tray is
    // open (logic/reportCards.js). A view preference, per account, per report card.
    reportHidden: loadHidden(), reportTrayOpen: false, reportOpenBlocks: [],
    // Sessions (logic/sessions.js): every conversation and task, the active thread's id, and
    // the Sessions page's search and space filter.
    sessions: [], sessionId: null, sessionsQuery: "", sessionsFilter: null,
    // Spaces (logic/spacesLive.js): saved spaces from svc-udr (null = not loaded), the inline
    // new-space field, the space page's key and its rename field.
    spaces: null, spLoading: false, spError: "", spNew: false, spNewName: "", spBusy: false,
    spaceKey: null, spRenaming: false, spRenameText: "", spaceAsk: "",
    signedIn: false, email: "", openObj: 0, frame: 0,
    orchOpen: false, orchTask: null, orchDone: 0, orchQuery: "",
    // Dock chat transcript (compliance orchestrator) and its drag-resized width.
    // orchW null = the default width: half the space beside the navigator, never under the
    // flow's own (renderVals orchDefaultW). vw is the window width the resize listener keeps.
    ccChat: [], ccBusy: false, orchW: null, ccStepsOpen: {}, vw: null,
    // Certificate ids whose evidence request has been approved into the queue.
    ccRequested: {}, emCertId: null,
    // The "Record result" panel under a certificate row: which row, the finding, the note.
    ccCopied: null, ccHvId: null, ccHvOutcome: "", ccHvNote: "", ccHvBusy: false, ccHvError: "",
    // The certificate whose file is downloading (one at a time).
    ccDlId: null,
    // Documents/photos staged to ride along with the next chat question.
    ccFiles: [],
    // Partial answer while a turn streams: steps and zones as they arrive.
    // NOT ccLive — that name already holds the live certificate register (ccData()).
    ccStream: null,
    // Which turn the trace rail is showing. null = follow the conversation (the live run
    // while one is going, otherwise the newest answered turn).
    ccTraceIdx: null,
    // Seconds a running turn has been going, bumped once a second so the rail's clock
    // keeps moving between stream events rather than freezing on the last one.
    ccTick: 0,
    // Inline question editing in the transcript.
    ccEditIdx: null, ccEditText: "",
    // Per-offer in-flight flags, keyed cert_id:kind.
    ccOfferBusy: {},
    cronsGone: [], cronPulse: -1,
    flow: null, flowDone: "", fSubject: "", fVendor: "", fSpec: "", fLabel: "", fiVals: {}, bkLocked: true,
    // No building is guessed for a general "Ingest documents" open — the person picks one.
    role: "user", acctOpen: false, declStep: 0, declFor: "",
    // The building scope picker in the TopBar (logic/auth.js): whether its menu is open and
    // what has been typed into its search. A company can hold hundreds of buildings, so the
    // list is searched rather than scrolled; neither field is persisted, since a reload
    // should reopen on the current scope, not on a half-typed search.
    bldOpen: false, bldQuery: "",
    // asPct / asWeeks are the two Condition rules steppers. These are the values the build
    // ships with; the organisation's own rule (plenum_cafm.asset_condition_rules, read back
    // on GET /api/energy/condition/assets) replaces them as soon as that read lands, and a
    // step writes them through PUT /api/energy/condition/rules — see logic/assetsCondition.js.
    pq: "", asPct: 10, asWeeks: 3, asRuleSaving: false, asRuleError: "", asOpenB: [], asOpenS: [], iotOpen: null, asLocations: [], asAnoms: [], asReadings: [], asSections: [], asVar: null, asIntel: {}, inspQ: "", inspDraft: "", eScope: [], enMatrixOpen: false, enRatingCc: "UK", enRulesOpen: false, enPosByCc: {}, enOpenB: "Bishopsgate Tower", inv: null, invStage: 0, invSrcDone: 0, intTab: 0, intQ: "", intOpen: [], intCat: null, intModal: null, intName: "", intUrl: "", intKeyShown: false,
    bkDate: "2026-09-16", bkWindow: "08:00–12:00",
    nv: { name: "", email: "", id: "", phone: "" }, nvSpec: "Lifts — LOLER",
    emTo: "", emSubject: "", emBody: "", emKicker: "", emKind: "",
    // A Decision-queue draft: the approvals item its send is recorded on (compliance engine
    // drafts only), and the words its confirmation uses (queueDraft.js).
    emQueueItemId: null, emSentLabel: "", emSentNote: "", emSample: false,
    // Support (logic/support.js): Support pressed and its first question not asked yet, the page
    // it was pressed on, the help topic open, the answer a "Not yet" was said to, the Support
    // space's Open/Resolved filter; and on a support email, the copy to the asker and the
    // request the send is recorded on.
    supportPending: false, supFrom: "", supTopic: SUPPORT_TOPICS[0].key, supNotYet: null, supFilter: null,
    // The index's own question field, and the topic the next question was asked from.
    supCustom: "", supAskedTopic: "",
    emCc: "", emSupportId: null,
    vendors: [],
    cFreq: "Daily", cDate: "2026-09-02", cTime: "02:00",
    ccPanel: false, ccCountries: ["UK"], ccStates: [], ccBuildings: [], ccTile: null,
    gBuilding: "Bishopsgate Tower", gBuildingKey: null, gChild: "asset", gTable: "building",
    glRegs: null, glRegsError: false, glFloors: {}, docOpen: "Bishopsgate Tower",
    // Documents section search and pagination — independent of the buildings table's own
    // (bldSearch/bldPage), since paging one list shouldn't move the other.
    docQuery: "", docPage: 0,
    ugText: "", ugParsed: false,
    vpVendor: "v1", vpTab: 0,
    // The Vendors directory's search and filter (renderVals vpList).
    vpDirQ: "", vpDirFilter: "All",
    // Contract terms panel, write side (logic/vendorsWrite.js). `vpConfirmArmed` is the
    // confirmation step in front of Confirm — it exists so the count of platform defaults
    // is read before those defaults become agreed values, not after. `vpEditField` is the
    // one term open for editing, and `vpEditValue` its draft; only one row edits at a time
    // because each save is its own PATCH.
    vpConfirmArmed: false, vpEditField: "", vpEditValue: "",
    // Which structured term (the labour rate card) is expanded on the Contract terms tab.
    vpCardOpen: "",
    // Which building a chat attachment is filed against (logic/chatBuilding.js).
    ...CB_DEFAULTS,
    // The held document this session is answering (logic/chatCases.js).
    ...CC_CASE_DEFAULTS,
    ccPivot: "buildings", ccTab: 0, ccFocus: { kind: "building", name: "Bishopsgate Tower" }, nyView: "building",
    ccQueue: null, ccQueueOpenId: null, currency: SCOPE0.currency, scCurPicked: !!SCOPE0.scCurPicked, scPortfolio: SCOPE0.scPortfolio, scBuilding: SCOPE0.scBuilding, pfList: null, pfOpen: false, scCountry: SCOPE0.scCountry, scPeriod: SCOPE0.scPeriod, scOpen: null, scQ: "", todayDone: {}, upIdx: null, upBatch: 0, lgTab: "ledger", lgStage: "all", lgCat: "all", trail: [], freq: "30 min", channels: ["In-platform"], queueFilter: "All",
    // Decision queue (queueLive.js): this browser's snoozes ("<company>|<item>" -> until ms),
    // whether snoozed cards are shown, and whether the Runs / Notify settings are open.
    queueSnoozes: {}, queueShowSnoozed: false, queueSettingsOpen: false,
    // How many rows of the full lists are on screen; what this person archived ({org, rows}, null
    // until the server says it keeps an archive); the P1 waiting for its second press; and the
    // rows behind each source's first page.
    queueShown: 20, todayShown: 20, queueArchShown: 20, queueArchive: null, queueShowArchived: false, queueArmed: null, queueRest: null,
    // Compliance register from svc-operations-intelligence (null = seed data shown).
    ccLive: null, ccLoading: false, ccError: "", ccLoadedAt: null, ccLastScan: null,
    // Scan runs on the page, not in the chat: these drive the status pill / LAST RUN.
    ccScanning: false, ccScanMsg: "",
    // Home page reads from svc-operations-intelligence (null = seed tiles shown). The raw
    // responses are kept; homeModel() shapes them once per load.
    homeRaw: null, homeLoading: false, homeError: "", homeLoadedAt: null,
    // Vendors page reads from svc-operations-intelligence (null = seed shown). Raw responses
    // are kept; vpModel() shapes them once per load.
    vpRaw: null, vpLoading: false, vpError: "", vpLoadedAt: null, vpEv: null, vpEvMonths: {},
    // Buildings table from svc-operations-intelligence (null = nothing loaded; the table is
    // DB-only and shows an empty state until the endpoint answers).
    bldLive: null, bldLoading: false, bldError: "", bldLoadedAt: null, bldMeta: null,
    // Buildings table search and pagination (buildingsLive.js) — client-side, over whatever
    // the register already loaded. bldPage is 0-indexed; a new search always lands on page 1.
    bldSearch: "", bldPage: 0,
    // Energy module's buildings list search and pagination (energy.js) — same shape as the
    // Buildings table's above, over the buildings already in scope.
    enBldQuery: "", enBldPage: 0,
    // Assets page's live asset register from svc-work-order-management (assetsLive.js) —
    // null = not loaded, the condition-scan section below it stays seed-only regardless.
    asLive: null, asLiveWos: null, asLiveLoading: false, asLiveError: "", asLiveLoadedAt: null,
    // Assets page's real buildings→assets tree (asLiveGroups in assetsLive.js): which
    // building groups are expanded, and the per-building cost-drivers cache (fetched lazily
    // the first time a group opens, keyed by building_id).
    asLiveOpenB: [], asLiveCost: {},
    // The whole Maintenance page, from svc-work-order-management's /api/maintenance routes
    // (maintenanceLive.js). mxRaw null = nothing has answered, and the page is empty and
    // says so — there is no seed behind it. mxGroup is the "Group by" control, which is a
    // server parameter (group_by) rather than a client-side regroup, so changing it re-reads.
    // mxAnswer is the Ask bar's last answer, with the endpoint each figure came from.
    mxRaw: null, mxLiveLoading: false, mxLiveError: "", mxLiveLoadedAt: null,
    mxGroup: "Priority", mxOpenG: null,
    mxAnswer: null, mxAsked: "", mxAskBusy: false, mxAskError: "",
    // The chat page's connection line: idle | checking | connected | unreachable, and the
    // size of the orchestrator's tool catalogue when it answered.
    chatLink: "idle", chatTools: null, chatLinkError: "",
    // Users & access (logic/users.js) — every user is invited and allocated to buildings
    // in local state; the building is the access boundary for viewing and ingestion alike.
    // Empty, not seeded — see saCompanies above for the whole reasoning. Five invented
    // people were on screen until the read answered: Amara Osei, Daniel Reyes and three
    // more, with @plenum-tech.com addresses, job titles, building allocations and query
    // counts. A pill beside the table did say "Sample data", but a table of named people
    // with email addresses is read as a staff list whatever the pill says.
    // usersLive fills the seed on a failed read, where the pill is the whole story.
    users: [], usOpen: null, usInviteOpen: false,
    usName: "", usEmail: "", usBlds: [], usIngest: false, usArmed: null,
    // Users & access: the invite form's role and ticked pages, and - per user id - a role
    // change that is being made on a row but is not saved yet (accessRoles.js, users.js).
    usRole: "", usPages: [], usAccess: {},
    // The live read behind them (logic/usersLive.js): the /api/admin/users summary object
    // (drives the header tiles) and the company's canonical live buildings list
    // [{id, name, building_code}] every admin domain resolves names against — usersLive
    // owns axBldsLive; auditLive and ingestionLive only read it.
    usSummary: null, axBldsLive: null, usLiveLoading: false, usLiveError: "", usLiveLoadedAt: null,
    // Ingestion audit trail (logic/auditTrail.js) — every flagged ingestion, clarification,
    // override and approval. The ingestion validation agent (logic/ingestion.js) prepends to it.
    // Empty, not seeded. This is the record of what actually happened, and it opened
    // showing things that had not: "Marcus Hale · Overridden · NovaClean FM is not an
    // approved vendor for Town Hall", "Amara Osei · Reassigned", each with a named person,
    // a document, a decision and an assessment. Of every screen in the product this is the
    // one a fabricated row does most damage on, because its entire purpose is to be
    // trusted as the account of record. auditLive fills the seed on a failed read.
    audit: [], auFilter: "All", auOpen: null,
    // The audit trail's filter bar. `auRange` opens on Today — the trail is read to answer
    // "what happened today", and All is one click away. auTotal is the server's own count,
    // filled by auLiveLoad; auNow exists so a test can pin the clock the ranges read.
    auQuery: "", auBuilding: "", auPerson: "", auRange: "Today", auTotal: 0, auNow: null,
    // Vendor audit trail (logic/vendorAudit.js), the page's second tab; read when opened.
    auTab: "ingestion", vaEvents: null, vaLoading: false, vaError: "", vaUnreadable: [],
    vaQuery: "", vaKind: "All", vaRange: "All", vaOpen: null, vaNow: null,
    // The person picker: a standing scope (everyone / admins / users), one name when one is
    // picked, and the popover's own open state and type-ahead.
    auPeopleScope: "", auPeopleOpen: false, auPeopleQuery: "", auPersonId: "",
    // The building picker, the same shape: the popover's open state and its type-ahead. The
    // building in force is auBuilding above — this pair is only how it gets chosen.
    auBldOpen: false, auBldQuery: "",
    // The register's own tallies, filled by auLiveLoad — counting the fetched page instead
    // would describe 200 rows beside a line that said 919.
    auByOutcome: {}, auActors: [],
    // The live trail behind it (logic/auditLive.js): {count, by_outcome} of the last
    // successful read — the shaped rows themselves replace `audit` in place.
    auLiveRaw: null, auLiveLoading: false, auLiveError: "", auLiveLoadedAt: null,
    // The ingestion validation agent (logic/ingestion.js) — runs for every ingestion, any
    // role, any document type, before anything is recorded as ingested.
    ingOn: false, ingPhase: "setup", ingB: "Riverside Court", ingDoc: 0, ingChecked: 0, ingSwitched: false, ingReason: "", ingOutcome: null,
    // The live conversation behind it (logic/ingestionLive.js): the raw case from the last
    // validate/clarify/reassign/decide response, the picked file (null = the selected
    // sample doc), the building selected at run start, the minted upload session id, and
    // the in-flight / offline-demo / error-bubble slices.
    ingCase: null, ingFile: null, ingB0: "", ingSessionId: "", ingBusy: false,
    ingOffline: false, ingLiveErr: "", ingLiveRetriable: false,
    // Super Admin console (logic/superAdmin.js) — platform-operator overlay, deliberately
    // separate from any single company's own admin app: onboards companies, does not operate them.
    // Empty, not seeded. The console used to mount holding four invented companies —
    // "Plenum Technologies · 8,420 cr", "Meridian REIT · 3,180 cr" — and show them for as
    // long as the companies read took to answer. Nothing on the screen said they were
    // samples: the "Showing sample data" note only appears once the read has FAILED, so
    // during a normal, successful login a platform operator was reading fabricated credit
    // consumption presented exactly as the real thing, then watching it change.
    //
    // The seed still exists and is still used, but only where it is true: superAdminLive
    // falls back to it when the backend is unreachable, and the banner says so. Until the
    // read answers, the list is empty and the console says it is loading.
    saOn: false, saSel: null, saNew: false, saName: "", saCc: "UK", saEmail: "",
    // Which console page is open: "companies" (onboarding) or "cost" (components/shell/PlatformCostPage.jsx).
    saPage: "companies",
    saCompanies: [],
    // Set only while a superadmin is viewing/acting as a company other than their own
    // (superAdmin.js's viewAsCompany/exitViewAsCompany) — null the rest of the time,
    // including for every non-superadmin account.
    viewOrgId: null, viewOrgName: null,
    // The live console behind it (logic/superAdminLive.js): raw {companies, credits}
    // responses (month_total/billing_note ride here) and the usage cards keyed by
    // organization_id — loaded when the overlay opens (auth.js's menu item), never at mount.
    saLiveRaw: null, saCardsLive: {}, saLiveCardError: "",
    saLiveLoading: false, saLiveError: "", saLiveLoadedAt: null,
    // The migration flow (logic/migration.js): the run that is open (mgId, persisted so a
    // reload lands back on it) and the status document the service last returned for it;
    // the staged upload; the decisions taken at the open gate, keyed as mgVals sets them and
    // dropped whenever the gate changes; the write gate's armed step; the recent-runs list.
    mgId: null, mgStatus: null, mgLoading: false, mgError: "", mgLoadedAt: null, mgBusy: "",
    mgFiles: [], mgCmms: "Custom", mgAuto: true, mgDec: {}, mgArmed: false, mgOpenNodes: {},
    mgList: null, mgListLoading: false, mgListError: ""
  };

  constructor() {
    super();
    // Class fields are initialised before this runs, so the stored slice is merged over
    // the defaults here. A reload therefore resumes the page it was on instead of
    // dropping back to the sign-in gate.
    Object.assign(this.state, loadSession());
    // Admin view is only ever offered to an account whose real role allows it; a stored
    // mode from before the role model, or from another account, is reset.
    if (this.state.role === "admin" && !canAdmin(this.state.account)) this.state.role = "user";
    // Same check for the Super Admin console: a stored saOn from a different, since-
    // switched-to account must not open it for whoever is actually signed in now.
    if (this.state.saOn && !(this.state.account && this.state.account.role === "superadmin")) this.state.saOn = false;
    if (this.state.viewOrgId && !(this.state.account && this.state.account.role === "superadmin")) {
      this.state.viewOrgId = null; this.state.viewOrgName = null;
    }
    // An instance is only an admin's or a user's to have (or a superadmin's while viewing as
    // a company — instances.js usesInstances). An account that has not picked one yet — a
    // session from before instances, or a picker left open — is shown the picker on load,
    // keeping its role, so an admin still goes on to the admin view. Once one is picked, a
    // reload never moves the page.
    const picks = usesInstances(this.state.account, this.state.viewOrgId);
    if (!picks || INSTANCE_KEYS.indexOf(this.state.instance) < 0) this.state.instance = null;
    // A superadmin viewing a company is asked only on the way into User view (auth.js), so a
    // reload in the admin view leaves them where they were - the picker would hide the bar that
    // holds "Exit" (review, 12 Oct 2026).
    const viewingAsAdmin = this.state.account && this.state.account.role === "superadmin" && this.state.role === "admin";
    if (this.state.signedIn && picks && !this.state.instance && !viewingAsAdmin) this.state.view = "instances";
    // A user with an access role reloads onto a page they hold, or Home (accessRoles.js) - a view
    // stored before the role was given, or before a page was unticked, is not reopened.
    if (viewOffLimits(this.state.account, this.state.view, this.state.module, this.state.spaceKey)) this.state.view = "home";
    // getActingOrg() (api/client.js) is a plain in-memory variable, not itself persisted —
    // every API call reads it directly, so a restored viewOrgId must be primed back into
    // it here, or every report keeps reading the account's own company regardless of what
    // state.viewOrgId now says.
    setActingOrg(this.state.viewOrgId || null);
    // The same for the instance (2 Nov 2026): setState hands it on only when it changes, so after
    // a reload every question went out with no space and Ops Brain answered certificate questions.
    setActiveSpace(this.state.instance || null);
    // The session list has its own store. The active session's transcript comes back from
    // its record, so the conversation page resumes as it was. Reports are server-owned now
    // (logic/reports.js's rpLoad, kicked off from componentDidMount) — nothing to restore
    // here; a reload that lands on "report" just waits for that load like any other page.
    this.state.sessions = loadSessions();
    const active = this.state.sessionId ? this.state.sessions.find((x) => x.id === this.state.sessionId) : null;
    if (active && active.kind === "chat") {
      // The transcript comes back into state either way, so the chat page still shows it
      // and the dock continues the same thread the moment it is opened — but a reload never
      // opens the dock itself; only asking something, or the orchestrator icon, does that.
      this.state.ccChat = active.turns || [];
    } else {
      this.state.sessionId = null;
    }
  }

  // One choke point for state, so one place to persist from: the reload slice on every
  // change, the session record whenever the transcript moves, and the two stores whenever
  // their lists change.
  setState(patch, cb) {
    const prev = this.state;
    super.setState(patch, cb);
    // A compliance view in an instance without Compliance IS Home, not only drawn as Home: left
    // as `cc`, the orchestrator was told the person was on the compliance page and Home's own
    // reads never ran (renderVals ccBlocked; pre-push review, 3 Nov 2026).
    // Done last (below), after this update's own hooks have run.
    const st = this.state;
    const toHome = (prev.view !== st.view || prev.instance !== st.instance || prev.module !== st.module)
      && (st.view === "cc" || st.view === "hg" || (st.view === "module" && st.module === "compliance"))
      && !instanceShowsModule(instanceReports(st), "Compliance");
    // Opening Buildings or Home re-reads a buildings register older than a minute
    // (buildingsLive.js bldIfStale), so what was hoisted or ingested elsewhere shows up.
    if (prev.view !== this.state.view && (this.state.view === "buildings" || this.state.view === "home")
      && typeof this.bldIfStale === "function") this.bldIfStale();
    // A building chosen in the scope bar is the one the Hoist Graph is on, there and after.
    if (prev.scBuilding !== this.state.scBuilding && this.state.scBuilding && this.state.scBuilding !== "all"
      && typeof this.glPick === "function") this.glPick(this.state.scBuilding);
    // The Hoist Graph's other registers, and the picked building's floors, are read only while
    // the Buildings page is up (graphLive.js glEnsure).
    if (this.state.view === "buildings" && (prev.view !== "buildings" || prev.bldLive !== this.state.bldLive
      || prev.gBuilding !== this.state.gBuilding || prev.gBuildingKey !== this.state.gBuildingKey
      || prev.gChild !== this.state.gChild)
      && typeof this.glEnsure === "function") this.glEnsure();
    // The backend answers from the active space's modules only, and can only do that if it is
    // told which space this is. Set here rather than at each switch so a restored session, a
    // sign-in and a company change all carry it too (api/client.js, agents/spaces.py).
    if (prev.instance !== this.state.instance) setActiveSpace(this.state.instance);
    if (prev.ccChat !== this.state.ccChat) this.sessionSync();
    // The rail's answer has its run (Correct, every step) whichever way it got on screen.
    if (prev.ccChat !== this.state.ccChat || prev.ccTraceIdx !== this.state.ccTraceIdx
      || prev.ccBusy !== this.state.ccBusy || prev.signedIn !== this.state.signedIn) this.crEnsureRun();
    if (prev.sessions !== this.state.sessions) saveSessions(this.state.sessions, undefined, this.state.sessionId);
    // Only a signed-in tab owns the stored session. A tab sitting on the gate writes nothing —
    // its animation ticks would otherwise erase the refresh token another tab is signed in with —
    // and the key is removed exactly once, on the way out. `prev` lets saveSession tell,
    // on that way out, whether the SHARED slot still belongs to this tab's own account.
    if (this.state.signedIn || prev.signedIn) saveSession(this.state, prev);
    // A user with an access role is never left on a view whose page they do not hold, nor on
    // the instance picker (accessRoles.js): either is Home for them.
    // Nor in an instance: one picked while they were a normal user would keep sending its space
    // with every question, and the chat answers only what the space AND the pages allow.
    const fix = {};
    if (toHome || viewOffLimits(st.account, st.view, st.module, st.spaceKey)) fix.view = "home";
    if (st.instance && isRoleUser(st.account)) fix.instance = null;
    if (Object.keys(fix).length) this.setState(fix);
    // The address and the tab follow a move (logic/routing.js), after any fix above has
    // settled where the person actually is.
    if (typeof this.routeAfterChange === "function") this.routeAfterChange(prev);
    if (typeof this.trailAfterChange === "function") this.trailAfterChange(prev);
    // The country the requests carry follows the scope bar (logic/scope.js).
    if (typeof this.scopeAfterChange === "function") this.scopeAfterChange();
  }
}

Object.assign(HoistraLogic.prototype, vendorAbnMethods, registerNumberMethods, coreMethods, complianceMethods, vendorsMethods, energyMethods, assetsConditionMethods, maintenanceMethods, integrationsMethods, complianceLiveMethods, homeLiveMethods, queueLiveMethods, cronMethods, cronsPageMethods, memoriesPageMethods, skillLabMethods, tracesPageMethods, correctionMethods, documentsRegisterMethods, vendorsLiveMethods, vendorsQueueMethods, vendorsWriteMethods, chatBuildingMethods, chatCaseMethods, buildingsLiveMethods, energyLiveMethods, assetsLiveMethods, assetsVendorMethods, vendorAuditMethods, maintenanceLiveMethods, buildingsCrudMethods, documentsCrudMethods, orgExportMethods, dataResetMethods, buildingsGraphMethods, buildingPropertyMethods, graphLiveMethods, chatMethods, sessionsMethods, spacesMethods, reportsMethods, authMethods, usersMethods, usersLiveMethods, auditMethods, auditLiveMethods, ingestionMethods, ingestionLiveMethods, superAdminMethods, superAdminLiveMethods, platformCostMethods, reportCardsAdminMethods, choiceMethods, supportMethods, instancesMethods, vendorHoistMethods, vendorMasterMethods, vendorDeleteMethods, hoistGraphMethods, vendorBuildingsMethods, migrationMethods, emailHistoryMethods, renderValsMethods, routingMethods, scopeMethods, todayMethods, ledgerMethods, ctaMethods, portfoliosMethods);
// Each page's register loader runs only for an account that holds its page (accessRoles.js).
// Done here, once every loader is on the prototype, so it holds for every caller of one.
guardLoaders(HoistraLogic.prototype);
