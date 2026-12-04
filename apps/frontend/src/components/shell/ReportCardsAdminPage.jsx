// ReportCardsAdminPage — the Super Admin console's Scheduled cards page: every company's
// report cards, how often each refreshes, what it cost and will cost, with Pause / Resume /
// Remove. `vals` carries the rca* view model (logic/reportCardsAdmin.js); styling shares
// styles/platformcost.css with the Platform cost page.
import React from 'react';

function Cards({ cards }) {
  return (
    <ul className="pc-cards">
      {cards.map((c) => (
        <li key={c.label} className="pc-card">
          <div className="pc-card-label">{c.label}</div>
          <div className="pc-card-value pc-num">{c.value}</div>
          <div className="pc-card-hint">{c.hint}</div>
        </li>
      ))}
    </ul>
  );
}

function Actions({ r }) {
  if (r.confirming) {
    return (
      <div className="rca-confirm" role="group" aria-label={'Remove ' + r.name}>
        <span>Remove?</span>
        <button type="button" className="pc-btn rca-danger" onClick={r.remove} disabled={r.busy}>
          <i className="ph ph-trash" aria-hidden="true"></i>{r.busy ? 'Removing…' : 'Remove'}
        </button>
        <button type="button" className="pc-btn" onClick={r.cancelRemove} disabled={r.busy}>Keep</button>
      </div>
    );
  }
  return (
    <div className="rca-actions">
      {r.canToggle ? (
        <button type="button" className={'pc-btn' + (r.toggleLabel === 'Pause' && r.hot ? ' pc-btn--accent' : '')} onClick={r.toggle} disabled={r.busy}>
          <i className={'ph ' + r.toggleIcon} aria-hidden="true"></i>{r.busy ? 'Saving…' : r.toggleLabel}
        </button>
      ) : null}
      <button type="button" className="pc-icon-btn" onClick={r.askRemove} disabled={r.busy} aria-label={'Remove ' + r.name} title="Remove card">
        <i className="ph ph-trash"></i>
      </button>
    </div>
  );
}

export default function ReportCardsAdminPage({ vals }) {
  const st = vals.rcaStatus || {};
  const rows = vals.rcaRows || [];
  return (
    <div className="pc">
      <header className="pc-head">
        <div>
          <h1 className="pc-title">Scheduled cards</h1>
          <p className="pc-sub">Report cards that re-ask their question on a schedule. Every refresh is a paid model run.</p>
        </div>
        <div className="pc-controls">
          <button type="button" className="pc-btn" onClick={vals.rcaReload} disabled={st.loading || st.refreshing}>
            <i className={'ph ph-arrow-clockwise' + (st.loading || st.refreshing ? ' is-spinning' : '')} aria-hidden="true"></i>
            {st.loading || st.refreshing ? 'Reading…' : 'Refresh'}
          </button>
          {vals.rcaReadAt ? <span className="pc-readat">{vals.rcaReadAt}</span> : null}
        </div>
      </header>

      {st.error ? (
        <div className="pc-callout" role="alert">
          <i className="ph ph-warning-circle" aria-hidden="true"></i>
          <div>
            <strong>Scheduled cards could not be read.</strong>
            <p>{st.error}</p>
          </div>
          <button type="button" className="pc-btn" onClick={st.retry}>Try again</button>
        </div>
      ) : null}

      {st.loading ? <p className="pc-quiet">Reading every company's cards…</p> : null}

      {vals.rcaCards ? (
        <div className={'pc-body' + (st.refreshing ? ' is-refreshing' : '')} aria-busy={st.refreshing ? 'true' : 'false'}>
          <Cards cards={vals.rcaCards} />
          {vals.rcaSummary ? <p className="pc-answer rca-summary">{vals.rcaSummary}</p> : null}

          <section className="pc-section" aria-labelledby="rca-list">
            <div className="pc-section-head">
              <h2 className="pc-h2" id="rca-list">Cards</h2>
              <div className="rca-filters" role="group" aria-label="Show">
                {(vals.rcaFilters || []).map((f) => (
                  <button key={f.key} type="button" className="rca-filter" aria-pressed={f.current} onClick={f.pick}>
                    {f.label}<span className="pc-num">{f.count}</span>
                  </button>
                ))}
              </div>
            </div>
            {rows.length ? (
              <div className="pc-table-wrap">
                <table className="pc-table rca-table">
                  <thead>
                    <tr>
                      <th scope="col" className="pc-left">Card</th>
                      <th scope="col" className="pc-left">Refreshes</th>
                      <th scope="col" className="pc-left">Status</th>
                      <th scope="col">Last run</th>
                      <th scope="col">Runs, 30 days</th>
                      <th scope="col">Cost, 30 days</th>
                      <th scope="col">Next 30 days</th>
                      <th scope="col"><span className="rca-sr">Actions</span></th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.id} className={r.state === 'paused' ? 'is-paused' : ''}>
                        <th scope="row" className="pc-left rca-card">
                          <span className="rca-name" title={r.prompt}>{r.name}</span>
                          <span className="rca-meta">{r.company}{' · '}{r.owner}</span>
                        </th>
                        <td className="pc-left">
                          <span className="rca-cadence">{r.cadence}</span>
                          <span className={'rca-meta' + (r.hot ? ' rca-hot' : '')}>
                            {r.hot ? <i className="ph ph-lightning" aria-hidden="true"></i> : null}{r.perDay}
                          </span>
                        </td>
                        <td className="pc-left">
                          <span className={'rca-pill rca-pill--' + r.state} title={r.error || undefined}>{r.stateLabel}</span>
                          {r.nextRun !== '—' ? <span className="rca-meta">Next {r.nextRun}</span> : null}
                        </td>
                        <td>{r.lastRun}</td>
                        <td>{r.runs}</td>
                        <td>
                          <span className="pc-strong">{r.cost}</span>
                          {r.perRun ? <span className="rca-meta">{r.perRun}</span> : null}
                        </td>
                        <td>{r.projected}</td>
                        <td className="rca-actions-cell"><Actions r={r} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="pc-quiet">{vals.rcaEmpty}</p>
            )}
            <p className="pc-quiet">
              Pausing stops a card's refreshes and keeps everything else — its question and its answers stay on its owner's report, and Resume picks the schedule up from now. Remove takes the card off its owner's report. Both are recorded in the audit trail with your name.
            </p>
          </section>
        </div>
      ) : null}
    </div>
  );
}
