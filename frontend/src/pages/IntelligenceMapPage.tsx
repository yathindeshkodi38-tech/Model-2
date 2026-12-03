import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { AlertCircle, Layers, Maximize2, RefreshCw } from "lucide-react";
import { fetchClaims, fetchGmwLayer } from "../api/client";
import type { ClaimSummary, GmwFeatureCollection, Verdict } from "../types/tideproof";
import { VERDICT_STYLES } from "../components/VerdictPill";
import { ClaimInspectorDrawer } from "../components/ClaimInspectorDrawer";

interface IntelligenceMapPageProps {
  onOpenVerification: (claimId: string) => void;
}

const VERDICT_FILTERS: Array<{ value: "ALL" | Verdict; label: string }> = [
  { value: "ALL", label: "All" },
  { value: "CONSISTENT", label: "Consistent" },
  { value: "CONTRADICTED", label: "Contradicted" },

  { value: "NOT YET VERIFIABLE", label: "Not Yet Verifiable" },
  { value: "DISPUTED", label: "Disputed" },
];

const DEFAULT_CENTER: [number, number] = [11.428, 79.787]; // [lat, lng]
const DEFAULT_ZOOM = 13;

function computeLeafletBounds(features: Array<{ geometry: { coordinates: unknown } }>): L.LatLngBounds | null {
  const bounds = L.latLngBounds([]);
  let hasPoint = false;

  const visitCoords = (node: unknown) => {
    if (!Array.isArray(node)) return;
    if (
      node.length >= 2 &&
      typeof node[0] === "number" &&
      typeof node[1] === "number"
    ) {
      bounds.extend([node[1], node[0]]); // GeoJSON [lng, lat] -> Leaflet [lat, lng]
      hasPoint = true;
      return;
    }
    for (const child of node) {
      visitCoords(child);
    }
  };

  for (const feat of features) {
    visitCoords(feat.geometry.coordinates);
  }
  return hasPoint && bounds.isValid() ? bounds : null;
}

export function IntelligenceMapPage({ onOpenVerification }: IntelligenceMapPageProps) {
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const osmLayerRef = useRef<L.TileLayer | null>(null);
  const offlineGroupRef = useRef<L.LayerGroup | null>(null);
  const gmwGroupRef = useRef<L.LayerGroup | null>(null);
  const claimsGroupRef = useRef<L.LayerGroup | null>(null);

  const [claims, setClaims] = useState<ClaimSummary[]>([]);
  const [gmwData, setGmwData] = useState<GmwFeatureCollection | null>(null);
  const [offlineGeoJson, setOfflineGeoJson] = useState<GeoJSON.FeatureCollection | null>(null);

  const [selectedClaim, setSelectedClaim] = useState<ClaimSummary | null>(null);
  const [activeFilter, setActiveFilter] = useState<"ALL" | Verdict>("ALL");
  const [showGmw, setShowGmw] = useState<boolean>(true);
  const [highlightOverlaps, setHighlightOverlaps] = useState<boolean>(true);
  const [offlineBasemap, setOfflineBasemap] = useState<boolean>(false);
  const [tileFallbackReason, setTileFallbackReason] = useState<string | null>(null);
  const [mapReady, setMapReady] = useState<boolean>(false);

  const [loadingClaims, setLoadingClaims] = useState<boolean>(true);
  const [loadingGmw, setLoadingGmw] = useState<boolean>(true);
  const [claimsError, setClaimsError] = useState<string | null>(null);
  const [gmwError, setGmwError] = useState<string | null>(null);
  const [offlineError, setOfflineError] = useState<string | null>(null);

  // 1. Load offline coastal GeoJSON independently
  useEffect(() => {
    const controller = new AbortController();
    fetch("/pichavaram_offline_basemap.geojson", { signal: controller.signal })
      .then((res) => {
        if (!res.ok) throw new Error(`Offline basemap HTTP ${res.status}`);
        return res.json();
      })
      .then((data) => {
        setOfflineGeoJson(data as GeoJSON.FeatureCollection);
        setOfflineError(null);
      })
      .catch((err) => {
        if (err instanceof Error && err.name === "AbortError") return;
        setOfflineError("Local coastal GeoJSON fallback could not be loaded.");
      });
    return () => controller.abort();
  }, []);

  // 2. Load claims and GMW layer independently
  const loadBackendLayers = useCallback(() => {
    const claimsController = new AbortController();
    const gmwController = new AbortController();

    setLoadingClaims(true);
    setClaimsError(null);
    fetchClaims(undefined, claimsController.signal)
      .then((res) => {
        setClaims(res.claims);
        setClaimsError(null);
      })
      .catch((err) => {
        if (err instanceof Error && err.name === "AbortError") return;
        setClaimsError(
          err instanceof Error ? err.message : "Failed to load plantation claims from backend."
        );
      })
      .finally(() => {
        if (!claimsController.signal.aborted) setLoadingClaims(false);
      });

    setLoadingGmw(true);
    setGmwError(null);
    fetchGmwLayer(undefined, gmwController.signal)
      .then((res) => {
        setGmwData(res);
        setGmwError(null);
      })
      .catch((err) => {
        if (err instanceof Error && err.name === "AbortError") return;
        setGmwError(
          err instanceof Error ? err.message : "Failed to load historical GMW baseline layer."
        );
      })
      .finally(() => {
        if (!gmwController.signal.aborted) setLoadingGmw(false);
      });

    return () => {
      claimsController.abort();
      gmwController.abort();
    };
  }, []);

  useEffect(() => {
    const cancel = loadBackendLayers();
    return cancel;
  }, [loadBackendLayers]);

  const filteredClaims = useMemo(() => {
    if (activeFilter === "ALL") return claims;
    return claims.filter((c) => c.verdict === activeFilter);
  }, [claims, activeFilter]);

  useEffect(() => {
    if (selectedClaim && !filteredClaims.some((c) => c.claim_id === selectedClaim.claim_id)) {
      setSelectedClaim(null);
    }
  }, [filteredClaims, selectedClaim]);

  const countsByVerdict = useMemo(() => {
    const counts: Record<string, number> = {
      ALL: claims.length,
      CONSISTENT: 0,
      CONTRADICTED: 0,

      "NOT YET VERIFIABLE": 0,
      DISPUTED: 0,
    };
    for (const c of claims) {
      counts[c.verdict] = (counts[c.verdict] ?? 0) + 1;
    }
    return counts;
  }, [claims]);

  const totalAreaHa = useMemo(
    () => filteredClaims.reduce((acc, c) => acc + c.claimed_area_ha, 0),
    [filteredClaims]
  );

  // Initialize Leaflet + OpenStreetMap (no API key required)
  useEffect(() => {
    if (!mapContainerRef.current || mapRef.current) return;

    const map = L.map(mapContainerRef.current, {
      center: DEFAULT_CENTER,
      zoom: DEFAULT_ZOOM,
      zoomControl: false,
    });

    L.control.zoom({ position: "bottomright" }).addTo(map);

    const osmLayer = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
      maxZoom: 19,
    });

    let tileErrorCount = 0;
    osmLayer.on("tileerror", () => {
      tileErrorCount += 1;
      if (tileErrorCount >= 4) {
        setOfflineBasemap(true);
        setTileFallbackReason(
          "Online OpenStreetMap tiles unavailable; switched automatically to offline coastal GeoJSON."
        );
      }
    });
    osmLayer.addTo(map);
    osmLayerRef.current = osmLayer;

    offlineGroupRef.current = L.layerGroup();
    gmwGroupRef.current = L.layerGroup().addTo(map);
    claimsGroupRef.current = L.layerGroup().addTo(map);

    mapRef.current = map;
    setMapReady(true);

    return () => {
      map.remove();
      mapRef.current = null;
      osmLayerRef.current = null;
      offlineGroupRef.current = null;
      gmwGroupRef.current = null;
      claimsGroupRef.current = null;
      setMapReady(false);
    };
  }, []);

  // Sync offline basemap toggle
  useEffect(() => {
    const map = mapRef.current;
    const osm = osmLayerRef.current;
    const offGroup = offlineGroupRef.current;
    if (!map || !osm || !offGroup || !mapReady) return;

    offGroup.clearLayers();
    if (offlineGeoJson) {
      L.geoJSON(offlineGeoJson, {
        interactive: false,
        style: (feat) => {
          const kind = feat?.properties?.kind;
          if (kind === "waterway") {
            return { color: "#94A3B8", weight: 1, fillColor: "#E0F2FE", fillOpacity: 0.7 };
          }
          if (kind === "coastline") {
            return { color: "#94A3B8", weight: 1.5 };
          }
          return { color: "#CBD5E1", weight: 1, fillColor: "#F1F5F9", fillOpacity: 0.85 };
        },
      }).addTo(offGroup);
    }

    if (offlineBasemap) {
      if (map.hasLayer(osm)) map.removeLayer(osm);
      if (!map.hasLayer(offGroup)) offGroup.addTo(map);
      offGroup.eachLayer((l) => {
        if ("bringToBack" in l && typeof l.bringToBack === "function") {
          (l as L.Path).bringToBack();
        }
      });
    } else {
      if (map.hasLayer(offGroup)) map.removeLayer(offGroup);
      if (!map.hasLayer(osm)) osm.addTo(map);
    }
  }, [offlineGeoJson, offlineBasemap, mapReady]);

  // Sync GMW baseline layer
  useEffect(() => {
    const gmwGroup = gmwGroupRef.current;
    if (!gmwGroup || !mapReady) return;

    gmwGroup.clearLayers();
    if (!showGmw || !gmwData) return;

    L.geoJSON(gmwData as unknown as GeoJSON.GeoJsonObject, {
      interactive: false,
      style: {
        color: "#0F766E",
        weight: 1,
        dashArray: "4, 3",
        fillColor: "#0F766E",
        fillOpacity: 0.14,
      },
    }).addTo(gmwGroup);
  }, [gmwData, showGmw, mapReady]);

  // Sync Claims polygons, overlap highlights, and selection
  useEffect(() => {
    const claimsGroup = claimsGroupRef.current;
    if (!claimsGroup || !mapReady) return;

    claimsGroup.clearLayers();

    for (const claim of filteredClaims) {
      const style = VERDICT_STYLES[claim.verdict];
      const isSelected = selectedClaim?.claim_id === claim.claim_id;
      const hasOverlap = claim.overlap_ids.length > 0;

      const feature: GeoJSON.Feature = {
        type: "Feature",
        properties: { claim_id: claim.claim_id },
        geometry: claim.geometry as unknown as GeoJSON.Geometry,
      };

      const layer = L.geoJSON(feature, {
        style: () => ({
          color: isSelected
            ? "#0F172A"
            : highlightOverlaps && hasOverlap
            ? "#5B21B6"
            : style.mapStroke,
          weight: isSelected ? 3 : highlightOverlaps && hasOverlap ? 2.5 : 1.5,
          dashArray: !isSelected && highlightOverlaps && hasOverlap ? "5, 3" : undefined,
          fillColor: style.mapFill,
          fillOpacity: isSelected ? 0.45 : 0.3,
        }),
      });

      layer.on("click", () => {
        setSelectedClaim(claim);
      });
      layer.addTo(claimsGroup);
    }
  }, [filteredClaims, selectedClaim, highlightOverlaps, mapReady]);

  const handleFitBounds = () => {
    const map = mapRef.current;
    if (!map) return;
    const bounds = computeLeafletBounds(filteredClaims);
    if (bounds) {
      map.fitBounds(bounds, { padding: [70, 70], maxZoom: 15 });
    } else {
      map.setView(DEFAULT_CENTER, DEFAULT_ZOOM);
    }
  };

  const layerErrors = [claimsError, gmwError, offlineError].filter(Boolean) as string[];
  const isLoading = loadingClaims || loadingGmw;

  return (
    <div className="relative w-full h-[calc(100vh-56px)] bg-[#F8FAFC] overflow-hidden">
      {/* Map Canvas (wrapped in isolated stacking context; ref className stays static) */}
      <div className="w-full h-full relative z-0 isolate">
        <div ref={mapContainerRef} className="w-full h-full" />
      </div>

      {/* Top-Left Floating Layer & Filter Panel */}
      <section
        aria-label="Layers and Filters"
        className="absolute top-4 left-4 w-80 max-w-[calc(100vw-2rem)] bg-white border border-[#E2E8F0] rounded-lg p-4 z-10 space-y-4"
      >
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <Layers className="w-4 h-4 text-[#0F766E]" />
            <h1 className="text-sm font-semibold text-[#0F172A]">
              Pichavaram Corridor
            </h1>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-[11px] font-medium text-[#64748B] tabular-nums">
              {loadingClaims ? "Loading..." : `${filteredClaims.length} plots`}
            </span>
            <button
              type="button"
              onClick={handleFitBounds}
              title="Fit map to visible plots"
              className="p-1 rounded border border-[#E2E8F0] text-[#475569] hover:bg-[#F1F5F9] cursor-pointer"
            >
              <Maximize2 className="w-3 h-3" />
            </button>
          </div>
        </div>

        {/* Layer Toggles */}
        <div className="space-y-2 pt-1 border-t border-[#E2E8F0]">
          <label className="flex items-center justify-between text-xs text-[#475569] cursor-pointer select-none py-1">
            <span>Historical GMW Baseline (2020)</span>
            <input
              type="checkbox"
              checked={showGmw}
              onChange={(e) => setShowGmw(e.target.checked)}
              className="accent-[#0F766E] w-3.5 h-3.5 cursor-pointer"
            />
          </label>
          <label className="flex items-center justify-between text-xs text-[#475569] cursor-pointer select-none py-1">
            <span>Highlight Overlapping Claims</span>
            <input
              type="checkbox"
              checked={highlightOverlaps}
              onChange={(e) => setHighlightOverlaps(e.target.checked)}
              className="accent-[#0F766E] w-3.5 h-3.5 cursor-pointer"
            />
          </label>
          <label className="flex items-center justify-between text-xs text-[#475569] cursor-pointer select-none py-1">
            <span>Offline Coastal GeoJSON</span>
            <input
              type="checkbox"
              checked={offlineBasemap}
              onChange={(e) => {
                setOfflineBasemap(e.target.checked);
                if (!e.target.checked) setTileFallbackReason(null);
              }}
              className="accent-[#0F766E] w-3.5 h-3.5 cursor-pointer"
            />
          </label>
          <p className="text-[10px] text-[#64748B]">
            Basemap: {offlineBasemap ? "Offline Coastal GeoJSON" : "OpenStreetMap (No API Key)"}
          </p>
        </div>

        {/* Verdict Filter Pills */}
        <div className="pt-2 border-t border-[#E2E8F0]">
          <p className="text-[11px] font-medium text-[#64748B] uppercase tracking-wider mb-2">
            Filter by Verdict
          </p>
          <div className="flex flex-wrap gap-1.5">
            {VERDICT_FILTERS.map((f) => {
              const isActive = activeFilter === f.value;
              return (
                <button
                  key={f.value}
                  type="button"
                  onClick={() => setActiveFilter(f.value)}
                  className={`px-2.5 py-1 rounded-full text-xs font-medium border transition-colors cursor-pointer tabular-nums ${
                    isActive
                      ? "bg-[#F0FDFA] border-[#0F766E] text-[#0F766E]"
                      : "bg-white border-[#E2E8F0] text-[#475569] hover:bg-[#F1F5F9]"
                  }`}
                >
                  {f.label} ({countsByVerdict[f.value] ?? 0})
                </button>
              );
            })}
          </div>
        </div>

        {tileFallbackReason && (
          <div className="p-2.5 rounded-md bg-[#FFFBEB] border border-[#FDE68A] text-[11px] text-[#92400E]">
            {tileFallbackReason}
          </div>
        )}

        {layerErrors.length > 0 && (
          <div className="p-2.5 rounded-md bg-[#FFF1F2] border border-[#FECDD3] text-xs text-[#9F1239] space-y-2">
            {layerErrors.map((msg, i) => (
              <div key={i} className="flex items-start gap-2">
                <AlertCircle className="w-4 h-4 shrink-0 mt-0.5" />
                <span>{msg}</span>
              </div>
            ))}
            <button
              type="button"
              disabled={isLoading}
              onClick={() => loadBackendLayers()}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded bg-white border border-[#FECDD3] text-[11px] font-medium text-[#9F1239] hover:bg-[#FFE4E6] cursor-pointer"
            >
              <RefreshCw className={`w-3 h-3 ${isLoading ? "animate-spin" : ""}`} />
              <span>Retry Data Fetch</span>
            </button>
          </div>
        )}
      </section>

      {/* Bottom-Left Compact Legend & Summary */}
      <div className="absolute bottom-4 left-4 bg-white border border-[#E2E8F0] rounded-lg px-3.5 py-2.5 z-10 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-[#475569]">
        {(["CONSISTENT", "CONTRADICTED", "NOT YET VERIFIABLE", "DISPUTED"] as Verdict[]).map(
          (v) => (
            <span key={v} className="inline-flex items-center gap-1.5">
              <span
                className="w-2.5 h-2.5 rounded-xs border"
                style={{
                  backgroundColor: VERDICT_STYLES[v].mapFill,
                  borderColor: VERDICT_STYLES[v].mapStroke,
                  opacity: 0.75,
                }}
              />
              <span>{VERDICT_STYLES[v].label}</span>
            </span>
          )
        )}
        <span className="text-[#CBD5E1]">|</span>
        <span className="tabular-nums font-medium text-[#0F172A]">
          {totalAreaHa.toFixed(1)} ha visible
        </span>
      </div>

      {/* Right-Side Inspector Drawer */}
      <ClaimInspectorDrawer
        claim={selectedClaim}
        onClose={() => setSelectedClaim(null)}
        onOpenVerification={onOpenVerification}
      />
    </div>
  );
}
