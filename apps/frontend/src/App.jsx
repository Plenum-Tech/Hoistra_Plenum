import React from 'react';
import { useHoistra } from './logic/useHoistra.js';
import Gate from './screens/Gate.jsx';
import Navigator from './components/shell/Navigator.jsx';
import TopBar from './components/shell/TopBar.jsx';
import OrchestratorDock from './components/shell/OrchestratorDock.jsx';
import Home from './screens/Home.jsx';
import Today from './screens/Today.jsx';
import ValueLedger from './screens/ValueLedger.jsx';
import Answer from './screens/Answer.jsx';
import Chat from './screens/Chat.jsx';
import Vendors from './screens/Vendors.jsx';
import Module from './screens/Module.jsx';
import Compliance from './screens/Compliance.jsx';
import CustomReport from './screens/CustomReport.jsx';
import InspectionReports from './screens/InspectionReports.jsx';
import Sessions from './screens/Sessions.jsx';
import Space from './screens/Space.jsx';
import Integrations from './screens/Integrations.jsx';
import ConnectModal from './components/shell/ConnectModal.jsx';
import PasswordModal from './components/shell/PasswordModal.jsx';
import Buildings from './screens/Buildings.jsx';
import BuildingPage from './screens/BuildingPage.jsx';
import Users from './screens/Users.jsx';
import Crons from './screens/Crons.jsx';
import Memories from './screens/Memories.jsx';
import SkillLab from './screens/SkillLab.jsx';
import Traces from './screens/Traces.jsx';
import AuditTrail from './screens/AuditTrail.jsx';
import IngestionAgentModal from './components/shell/IngestionAgentModal.jsx';
import SuperAdminOverlay from './components/shell/SuperAdminOverlay.jsx';
import DecisionQueue from './components/shell/DecisionQueue.jsx';
import DetailDrawer from './components/shell/DetailDrawer.jsx';
import PortfolioManager from './components/shell/PortfolioManager.jsx';
import VendorDrawer from './components/shell/VendorDrawer.jsx';
import CommandPalette from './components/shell/CommandPalette.jsx';
import Toast from './components/shell/Toast.jsx';
import ReleaseBanner from './components/shell/ReleaseBanner.jsx';
import ReportBuilder from './components/shell/ReportBuilder.jsx';
import InstancePicker from './screens/InstancePicker.jsx';
import HoistVendors from './screens/HoistVendors.jsx';
import HoistGraph from './screens/HoistGraph.jsx';
import { preloadOpenUI } from './openui/host.js';

export default function App() {
  const vals = useHoistra();
  // The renderer for the orchestrator's OpenUI answers is its own chunk (src/openui), fetched once
  // the shell is idle after sign-in, so the first answer drawn with it never waits on the network.
  React.useEffect(() => {
    if (!vals.signedIn) return undefined;
    const idle = window.requestIdleCallback || ((cb) => window.setTimeout(cb, 1500));
    const cancel = window.cancelIdleCallback || window.clearTimeout;
    const id = idle(() => { preloadOpenUI().catch(() => {}); });
    return () => cancel(id);
  }, [vals.signedIn]);
  return (
    <div style={{ minHeight: "100vh", background: "var(--color-bg)", color: "var(--color-text)", fontFamily: "var(--font-body)", display: "flex", flexDirection: "column", paddingLeft: vals.shellPad }}>
      {vals.gated ? <Gate vals={vals} /> : null}
      {/* The instance picker after sign-in (logic/instances.js) stands alone: no navigator,
          top bar or dock behind it, since none of them knows the instance yet. */}
      {vals.isPicker ? <InstancePicker vals={vals} /> : null}
      {vals.signedIn && !vals.isPicker ? (
        <>
          {vals.acctOpen ? (
            <>
              <div onClick={vals.closeAcct} style={{ position: "fixed", inset: "0", zIndex: "30" }}></div>
            </>
          ) : null}
          {vals.bldOpen ? (
            <>
              <div onClick={vals.bldClose} style={{ position: "fixed", inset: "0", zIndex: "30" }}></div>
            </>
          ) : null}
          <Navigator vals={vals} />
          <ReportBuilder vals={vals} />
          <TopBar vals={vals} />
          {vals.orchOpen ? <OrchestratorDock vals={vals} /> : null}
        </>
      ) : null}
      {vals.isHome ? <Home vals={vals} /> : null}
      {vals.isToday ? <Today vals={vals} /> : null}
      {vals.isLedger ? <ValueLedger vals={vals} /> : null}
      {vals.isAnswer ? <Answer vals={vals} /> : null}
      {vals.isChat ? <Chat vals={vals} /> : null}
      {vals.isVP ? <Vendors vals={vals} /> : null}
      {vals.isVH ? <HoistVendors vals={vals} /> : null}
      {vals.isHG ? <HoistGraph vals={vals} /> : null}
      {vals.isModule ? <Module vals={vals} /> : null}
      {vals.isCC ? <Compliance vals={vals} /> : null}
      {vals.isReport ? <CustomReport vals={vals} /> : null}
      {vals.isInsp ? <InspectionReports vals={vals} /> : null}
      {vals.isSessions ? <Sessions vals={vals} /> : null}
      {vals.isSpace ? <Space vals={vals} /> : null}
      {vals.isInteg ? <Integrations vals={vals} /> : null}
      {vals.intModalOn ? <ConnectModal vals={vals} /> : null}
      {vals.pwOpen ? <PasswordModal vals={vals} /> : null}
      {vals.isBuildings ? <Buildings vals={vals} /> : null}
      {vals.isBuilding ? <BuildingPage vals={vals} /> : null}
      {vals.isUsers ? <Users vals={vals} /> : null}
      {vals.isCrons ? <Crons vals={vals} /> : null}
      {vals.isMemories ? <Memories vals={vals} /> : null}
      {vals.isSkillLab ? <SkillLab vals={vals} /> : null}
      {vals.isTraces ? <Traces vals={vals} /> : null}
      {vals.isAudit ? <AuditTrail vals={vals} /> : null}
      {vals.ingOn ? <IngestionAgentModal vals={vals} /> : null}
      {vals.saOn ? <SuperAdminOverlay vals={vals} /> : null}
      {vals.queueOpen ? <DecisionQueue vals={vals} /> : null}
      {vals.detailOpen ? <DetailDrawer vals={vals} /> : null}
      {vals.pfOpen ? <PortfolioManager vals={vals} /> : null}
      {vals.vendorDrawerOpen ? <VendorDrawer vals={vals} /> : null}
      {vals.paletteOpen ? <CommandPalette vals={vals} /> : null}
      {vals.toastOn ? <Toast vals={vals} /> : null}
      <ReleaseBanner />
    </div>
  );
}
