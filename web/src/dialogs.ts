import type { AppConfig, Curve, NodeRec, Summary } from "./data";
import { esc, int, pct } from "./format";

export function initAbout(summary: Summary): void {
  const dlg = document.getElementById("about-dialog") as HTMLDialogElement;
  document.getElementById("about-open")!.addEventListener("click", () => dlg.showModal());
  const c = summary.counts;
  const er = summary.entity_resolution;
  const at = (curves: Curve[] | undefined, t: number) => curves?.find((x) => x.threshold === t);
  const auto = er?.auto_accept ?? 88;
  const hint = at(er?.state_hint_only, auto);
  const cons = at(er?.state_hint_only_conservation, auto);
  const addr = at(er?.with_address, auto);
  const sources = summary.sources
    .map((s) => `<tr><th scope="row"><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a></th>
      <td>${esc(s.as_of)}</td><td>${esc(s.license)}</td></tr>`)
    .join("");
  const labeled = er?.labeled
    ? er.labeled.by_band.map((b) => `${esc(b.band)}: ${b.correct}/${b.n} correct (${pct(b.precision)})`).join("; ")
    : "not yet labeled";
  document.getElementById("about-body")!.innerHTML = `
    <h2 id="about-title">About the data</h2>
    <p>This map shows who Maine's conservation organizations are, where they hold land, how big they are, and how they connect to each other and to public agencies. It is built <strong>only from public records</strong>, and every link points back to the record it came from.</p>
    <h3>Sources</h3>
    <table class="sources-table"><thead><tr><th>Source</th><th>As of</th><th>Terms</th></tr></thead><tbody>${sources}</tbody></table>
    <h3>What counts as a link</h3>
    <ul>
      <li><strong>Grants</strong>: 990 Schedule I (grants over $5,000 to organizations) and 990-PF grant lists.</li>
      <li><strong>Federal awards and subawards</strong>: grants and cooperative agreements from NOAA, USFWS, the Forest Service, NRCS, NPS, USGS and conservation programs at EPA, from USAspending.gov.</li>
      <li><strong>Co-held land</strong>: parcels in Maine Conserved Lands with two holders (including state Land for Maine's Future project agreements), plus PAD-US joint-holder easements.</li>
      <li><strong>Related organizations</strong>: 990 Schedule R, and the structure of state agencies.</li>
      <li><strong>Coalition listing</strong>: listed in the Maine Land Trust Network directory. <strong>Data sharing</strong>: who publishes the datasets that feed PAD-US, by record count; the summary panel compares the national inventory with the current state layer.</li>
    </ul>
    <h3>Matching names to organizations</h3>
    <p>The IRS employer ID (EIN) is the master key. Federal award and parcel records have no EIN, so names are matched to the IRS Business Master File with a rarity-weighted fuzzy matcher, a hand-checked alias list (mergers, renames, typos) and a review band for uncertain matches, which are left out until reviewed.
    Checked against ${int(er?.gold_pairs)} grant recipients whose EIN the filer reported: at the auto-accept threshold, precision is ${pct(addr?.precision)} with an address and ${pct(hint?.precision)} with only a state (${pct(cons?.precision)} for conservation organizations). Hand-labeled sample: ${labeled}.</p>
    <h3>Known gaps, and how they show</h3>
    <ul>
      <li><strong>Most partnerships are never recorded</strong> in a filing or dataset. ${int(c.isolates)} Maine conservation organizations show <em>no recorded link</em>; that means no public record, not no relationship.</li>
      <li><strong>Small organizations file a 990-N postcard</strong> with no financial detail (${int(c.core_990n)} of ${int(c.core_orgs)} core organizations): drawn as hollow nodes, size unknown. 990-EZ filers (${int(c.core_990ez)}) don't itemize their grants.</li>
      <li><strong>Lag</strong>: the newest complete IRS tax year is 2024; PAD-US 4.1 dates from March 2025 and the national easement database stopped updating in January 2025. Maine Conserved Lands is current to ${esc(summary.sources.find((s) => s.key === "mcl")?.as_of ?? "")}.</li>
      <li><strong>Parcel lines are approximate</strong>: the state publishes Maine Conserved Lands as an inventory of approximate property boundaries, not legal boundaries or a survey. Showing land here does not mean it is open to the public; access is up to the landowner.</li>
      <li><strong>Withheld and unreported easements</strong>: some easements are withheld as sensitive, and reporting is voluntary; acreage means "publicly mapped".</li>
      <li><strong>Federal money that passes through the state</strong> (Forest Legacy, for example) reaches nonprofits only if a subaward was reported, and subaward reporting is incomplete.</li>
      <li><strong>${int(c.name_only_nodes)} holders aren't in current IRS records</strong> (dissolved, merged or never registered); they appear by name only.</li>
      <li><strong>The national inventory lags the state layer</strong>: ${int(summary.data_sharing.recent.parcels)} parcels (about ${int(Math.round(summary.data_sharing.recent.acres / 100) * 100)} acres) conserved since PAD-US took its ${summary.data_sharing.snapshot_year} snapshot of Maine Conserved Lands are likely missing from PAD-US.</li>
      <li><strong>Money arcs on the map</strong> connect only organizations that hold mapped land, drawn from the acre-weighted center of each one's land, not its office. Federal agencies and out-of-state funders hold no mapped Maine land, so their money shows in the network and the Federal money tab instead.</li>
      <li>Organizations only: no individual's name is collected from filings, parcels or awards.</li>
    </ul>
    <p class="note">Generated ${esc(summary.generated.slice(0, 10))}. Code: MIT. Each source keeps its own terms (above).</p>`;
}

export function initSuggest(nodes: NodeRec[], config: AppConfig): void {
  const dlg = document.getElementById("suggest-dialog") as HTMLDialogElement;
  const form = document.getElementById("suggest-form") as HTMLFormElement;
  const result = document.getElementById("suggest-result")!;
  document.getElementById("org-names")!.innerHTML = nodes
    .filter((n) => n.type !== "dataset")
    .map((n) => `<option value="${esc(n.name)}"></option>`)
    .join("");
  document.getElementById("suggest-open")!.addEventListener("click", () => {
    result.innerHTML = "";
    dlg.showModal();
  });
  document.getElementById("suggest-cancel")!.addEventListener("click", () => dlg.close());
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const fd = new FormData(form);
    const values = Object.fromEntries(["org_a", "org_b", "kind", "source_url", "note"].map((k) => [k, String(fd.get(k) ?? "").trim()]));
    const s = config.suggest;
    if (s?.formAction && s.fields) {
      // Google Forms accepts a plain POST; responses land in the form's linked Sheet for review.
      const body = new URLSearchParams();
      for (const [k, entry] of Object.entries(s.fields)) body.set(entry, values[k] ?? "");
      try {
        await fetch(s.formAction, { method: "POST", mode: "no-cors", body });
        result.innerHTML = `<p><strong>Thank you.</strong> Your suggestion is in the review queue. Nothing is published until it's checked against a public source.</p>`;
        form.reset();
      } catch {
        result.innerHTML = `<p>That didn't send (no connection?). Copy it instead:</p><pre>${esc(JSON.stringify(values, null, 1))}</pre>`;
      }
    } else {
      const text = JSON.stringify({ ...values, submitted: new Date().toISOString() }, null, 1);
      const blob = new Blob([text], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      result.innerHTML = `<p>The review form isn't connected on this copy of the site. Download your suggestion and send it along:</p>
        <p><a class="ghost" href="${url}" download="connection-suggestion.json">Download suggestion</a></p>`;
    }
  });
}
