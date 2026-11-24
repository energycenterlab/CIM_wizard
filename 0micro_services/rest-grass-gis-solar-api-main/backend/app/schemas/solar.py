from typing import Any, Dict, Optional

from pydantic import BaseModel, Field


class UploadImportInfo(BaseModel):
    epsg: Optional[int] = None
    warnings: list[str] = Field(default_factory=list)


class ResolutionInfo(BaseModel):
    nsres: float
    ewres: float


class SyntheticDSMResponse(BaseModel):
    status: str
    message: str
    location: str
    mapset: str
    session_id: int
    buildings_vector: str
    attrs_vector: Optional[str] = None
    height_source_mode: Optional[str] = None
    height_source_col: Optional[str] = None
    slope_min_deg: float
    slope_max_deg: float
    step_m: float
    res_m: float
    buffer_rasters: list[str] = Field(default_factory=list)
    dsm_raster: str
    dsm_type: str
    source_dsm_raster: Optional[str] = None
    source_dtm_raster: Optional[str] = None
    upload_import: UploadImportInfo
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class RealDSMResponse(BaseModel):
    status: str
    message: str
    location: str
    mapset: str
    session_id: int
    dsm_raster: str
    buildings_vector: str
    dsm_type: str
    resolution: ResolutionInfo
    upload_import: UploadImportInfo
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class DSMSmoothSlopeAspectResponse(BaseModel):
    status: str
    message: str
    location: str
    mapset: str
    session_id: int
    input_dsm_raster: str
    input_dsm_type: str
    smoothed_dsm: str
    slope_raster: str
    aspect_raster: str
    smoothing: Optional[str] = None
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class HorizonResponse(BaseModel):
    status: str
    message: str
    location: str
    mapset: str
    session_id: int
    dsm_raster: str
    horizon_output_base: str
    step: float
    distance: float
    maxdistance_m: float
    maxdistance_value: float
    nprocs: int
    outputs: list[str] = Field(default_factory=list)
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class RasterBounds(BaseModel):
    south: float
    west: float
    north: float
    east: float


class RasterPreviewResponse(BaseModel):
    status: str
    message: str
    location: str
    mapset: str
    layer: str
    raster: str
    bounds: RasterBounds
    png_base64: str


class BuildingsPreviewResponse(BaseModel):
    status: str
    location: str
    mapset: str
    vector: str
    feature_count: int
    geojson: Dict[str, Any]


class SuitableAreasPreviewResponse(BaseModel):
    status: str
    location: Optional[str] = None
    mapset: Optional[str] = None
    feature_count: int
    geojson: Dict[str, Any]


class BuildingRadiationPreviewResponse(BaseModel):
    status: str
    location: Optional[str] = None
    mapset: Optional[str] = None
    feature_count: int
    unit: Optional[str] = None
    radiation_min: Optional[float] = None
    radiation_max: Optional[float] = None
    geojson: Dict[str, Any]


class SolarRadiationResponse(BaseModel):
    status: str
    message: str
    location: str
    mapset: str
    session_id: int
    outputs_count: int
    nprocs_requested: int
    nprocs_effective: Optional[int] = None
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class OpenMeteoWeatherResponse(BaseModel):
    status: str
    message: str
    session_id: int
    location: str
    mapset: str
    weather_parquet_path: str
    first_timestamp: str
    last_timestamp: str
    latitude: float
    longitude: float
    weather_query_source: str
    start_date: str
    end_date: str
    target_freq: str
    row_count: int


class SuitableAreasParquetResponse(BaseModel):
    status: str
    message: str
    location: str
    mapset: str
    session_id: int
    suitable_vector: str
    suitable_vector_source: str
    suitable_areas_count: Optional[int] = None
    effective_area_column: str
    parquet_path: str
    warnings: list[str] = Field(default_factory=list)
    imports_summary: Dict[str, Any] = Field(default_factory=dict)
    imported_vectors: list[str] = Field(default_factory=list)
    chosen_suitable_areas_vector: str
    slope_min: Optional[float] = None
    slope_max: Optional[float] = None
    aspect_min: Optional[float] = None
    aspect_max: Optional[float] = None
    include_flat_roofs: Optional[bool] = None
    flat_slope_max: Optional[float] = None
    roof_type_counts: Dict[str, int] = Field(default_factory=dict)
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class AreaClearskyMeansParquetResponse(BaseModel):
    status: str
    message: str
    location: str
    mapset: str
    session_id: int
    parquet_path: str
    partitions_processed: int
    finalized_areas: int
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class PointsStaticParquetResponse(BaseModel):
    status: str
    message: str
    location: str
    mapset: str
    session_id: int
    buildings_vector: str
    input_dsm_raster: str
    smoothed_dsm: str
    slope_raster: str
    aspect_raster: str
    horizon_output_base: str
    horizon_step: float
    horizon_outputs_count: int
    parquet_path: str
    timeseries_root: str
    timeseries_partitions_compacted: int
    timeseries_partitions_already_single: int
    nprocs_requested: int
    nprocs_effective: Optional[int] = None
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class RealSkyBatchSimulationResponse(BaseModel):
    status: str
    message: str
    job_id: int
    location: str
    mapset: str
    session_id: int
    mode: str
    suitable_areas_parquet_path: str
    hot_root: str
    weather_input_mode: str
    weather_host_path: str
    timestamp_format: Optional[str] = None
    timezone: str
    out_root: str
    suitable_areas_count: Optional[int] = None
    timesteps_count: Optional[int] = None
    power_density_W_per_m2: float
    output_mode: str
    dc_ac_ratio: Optional[float] = None
    eta_inv_nom: Optional[float] = None
    eta_inv_ref: Optional[float] = None
    temp_model: str
    temp_class: Optional[str] = None
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class FastHorizonPVAreaSummary(BaseModel):
    suitable_area_id: int
    effective_area_m2: float
    slope_mean: float
    aspect_mean: float
    contributing_local_points: Optional[int] = None
    horizon_angle_count: Optional[int] = None
    external_horizon_source: Optional[str] = None
    external_horizon_angle_count: Optional[int] = None
    azimuth_normalization_applied: Optional[bool] = None
    annual_energy_dc_Wh: float
    annual_energy_ac_Wh: Optional[float] = None
    merged_horizon_profile_path: Optional[str] = None
    timeseries_path: Optional[str] = None


class FastHorizonPVArtifactsInfo(BaseModel):
    out_root: str
    timeseries_root: str


class FastHorizonPVSimulationResponse(BaseModel):
    status: str
    message: str
    job_id: int
    location: str
    mapset: str
    session_id: int
    suitable_areas_source: str
    weather_input_mode: str
    suitable_areas_count: int
    timesteps_count: int
    first_timestamp: str
    last_timestamp: str
    power_density_W_per_m2: float
    output_mode: str
    dc_ac_ratio: Optional[float] = None
    eta_inv_nom: Optional[float] = None
    eta_inv_ref: Optional[float] = None
    temp_model: str
    temp_class: Optional[str] = None
    artifacts: FastHorizonPVArtifactsInfo
    areas: list[FastHorizonPVAreaSummary] = Field(default_factory=list)
    result_manifest: list[Dict[str, Any]] = Field(default_factory=list)


class ValidationWeatherUploadResponse(BaseModel):
    status: str
    message: str
    session_id: int
    row_count: int
    first_timestamp: str
    last_timestamp: str
    column_map: Dict[str, str]
    timezone: str
    available_columns: list[str] = Field(default_factory=list)


class ValidationErrorMetric(BaseModel):
    model: str
    rmse_kw: float
    mae_kw: float
    bias_kw: float


class ValidationSimulationResponse(BaseModel):
    status: str
    message: str
    session_id: int
    models: list[str] = Field(default_factory=list)
    measured_col: Optional[str] = None
    row_count: int
    peak_kw: float
    error_metrics: list[ValidationErrorMetric] = Field(default_factory=list)


class ValidationChartResponse(BaseModel):
    status: str
    message: str
    session_id: int
    chart_type: str
    png_base64: str
