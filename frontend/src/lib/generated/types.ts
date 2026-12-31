
/**
 * GENERATED FILE. Do not edit manually.
 * Source: backend/scripts/export_openapi.py (all optional routers enabled).
 */

export type ApiPaths = {
  "/api/v1/admin/audit-logs": {
    get: {"operationId":"list_audit_logs_api_v1_admin_audit_logs_get","tags":["admin"]};
  };
  "/api/v1/admin/metrics": {
    get: {"operationId":"get_metrics_api_v1_admin_metrics_get","tags":["admin"]};
  };
  "/api/v1/admin/users": {
    get: {"operationId":"list_users_api_v1_admin_users_get","tags":["admin"]};
  };
  "/api/v1/admin/users/{user_id}": {
    get: {"operationId":"get_user_api_v1_admin_users__user_id__get","tags":["admin"]};
  };
  "/api/v1/admin/users/{user_id}/permissions": {
    patch: {"operationId":"update_permissions_api_v1_admin_users__user_id__permissions_patch","tags":["admin"]};
  };
  "/api/v1/admin/users/{user_id}/status": {
    patch: {"operationId":"update_user_status_api_v1_admin_users__user_id__status_patch","tags":["admin"]};
  };
  "/api/v1/auth/forgot-password": {
    post: {"operationId":"forgot_password_api_v1_auth_forgot_password_post","tags":["auth"]};
  };
  "/api/v1/auth/logout": {
    post: {"operationId":"logout_api_v1_auth_logout_post","tags":["auth"]};
  };
  "/api/v1/auth/me": {
    get: {"operationId":"me_api_v1_auth_me_get","tags":["auth"]};
  };
  "/api/v1/auth/mfa/disable": {
    post: {"operationId":"mfa_disable_api_v1_auth_mfa_disable_post","tags":["auth"]};
  };
  "/api/v1/auth/mfa/enable": {
    post: {"operationId":"mfa_enable_api_v1_auth_mfa_enable_post","tags":["auth"]};
  };
  "/api/v1/auth/mfa/verify": {
    post: {"operationId":"mfa_verify_api_v1_auth_mfa_verify_post","tags":["auth"]};
  };
  "/api/v1/auth/refresh": {
    post: {"operationId":"refresh_api_v1_auth_refresh_post","tags":["auth"]};
  };
  "/api/v1/auth/resend-verification": {
    post: {"operationId":"resend_verification_api_v1_auth_resend_verification_post","tags":["auth"]};
  };
  "/api/v1/auth/reset-password": {
    post: {"operationId":"reset_password_api_v1_auth_reset_password_post","tags":["auth"]};
  };
  "/api/v1/auth/sign-in": {
    post: {"operationId":"sign_in_api_v1_auth_sign_in_post","tags":["auth"]};
  };
  "/api/v1/auth/sign-up": {
    post: {"operationId":"sign_up_api_v1_auth_sign_up_post","tags":["auth"]};
  };
  "/api/v1/auth/verify-email": {
    post: {"operationId":"verify_email_api_v1_auth_verify_email_post","tags":["auth"]};
  };
  "/api/v1/crystal/analytics/summary": {
    get: {"operationId":"get_analytics_summary_api_v1_crystal_analytics_summary_get","tags":["crystal","crystal-analytics"]};
  };
  "/api/v1/crystal/analytics/tracking-summary": {
    get: {"operationId":"get_tracking_analytics_api_v1_crystal_analytics_tracking_summary_get","tags":["crystal","crystal-analytics"]};
  };
  "/api/v1/crystal/calibrations": {
    get: {"operationId":"list_calibrations_api_v1_crystal_calibrations_get","tags":["crystal"]};
    post: {"operationId":"create_calibration_api_v1_crystal_calibrations_post","tags":["crystal"]};
  };
  "/api/v1/crystal/calibrations/{calibration_id}": {
    get: {"operationId":"get_calibration_api_v1_crystal_calibrations__calibration_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/calibrations/{calibration_id}/review": {
    post: {"operationId":"review_calibration_api_v1_crystal_calibrations__calibration_id__review_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras": {
    get: {"operationId":"list_cameras_api_v1_crystal_cameras_get","tags":["crystal"]};
    post: {"operationId":"create_camera_api_v1_crystal_cameras_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/{camera_id}": {
    delete: {"operationId":"delete_camera_api_v1_crystal_cameras__camera_id__delete","tags":["crystal"]};
    get: {"operationId":"get_camera_api_v1_crystal_cameras__camera_id__get","tags":["crystal"]};
    patch: {"operationId":"update_camera_api_v1_crystal_cameras__camera_id__patch","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/{camera_id}/health": {
    get: {"operationId":"camera_health_api_v1_crystal_cameras__camera_id__health_get","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/{camera_id}/preview": {
    get: {"operationId":"camera_preview_api_v1_crystal_cameras__camera_id__preview_get","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/{camera_id}/preview/stream": {
    get: {"operationId":"camera_preview_stream_api_v1_crystal_cameras__camera_id__preview_stream_get","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/{camera_id}/runtime/start": {
    post: {"operationId":"start_camera_runtime_api_v1_crystal_cameras__camera_id__runtime_start_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/artifacts/{model_version_id}": {
    get: {"operationId":"runtime_artifact_api_v1_crystal_cameras_runtime_artifacts__model_version_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/calibrations/{calibration_id}": {
    get: {"operationId":"runtime_calibration_api_v1_crystal_cameras_runtime_calibrations__calibration_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/events": {
    post: {"operationId":"runtime_events_api_v1_crystal_cameras_runtime_events_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/heartbeat": {
    post: {"operationId":"runtime_heartbeat_api_v1_crystal_cameras_runtime_heartbeat_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/industrial/ack": {
    post: {"operationId":"runtime_industrial_ack_api_v1_crystal_cameras_runtime_industrial_ack_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/industrial/config": {
    get: {"operationId":"runtime_industrial_config_api_v1_crystal_cameras_runtime_industrial_config_get","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/industrial/connection": {
    post: {"operationId":"runtime_industrial_connection_api_v1_crystal_cameras_runtime_industrial_connection_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/industrial/deliveries": {
    get: {"operationId":"runtime_industrial_deliveries_api_v1_crystal_cameras_runtime_industrial_deliveries_get","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/industrial/deliveries/{delivery_id}/broker-ack": {
    post: {"operationId":"runtime_industrial_broker_ack_api_v1_crystal_cameras_runtime_industrial_deliveries__delivery_id__broker_ack_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/industrial/deliveries/{delivery_id}/failure": {
    post: {"operationId":"runtime_industrial_delivery_failure_api_v1_crystal_cameras_runtime_industrial_deliveries__delivery_id__failure_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/industrial/trigger": {
    post: {"operationId":"runtime_industrial_trigger_api_v1_crystal_cameras_runtime_industrial_trigger_post","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/recipe": {
    get: {"operationId":"runtime_recipe_api_v1_crystal_cameras_runtime_recipe_get","tags":["crystal"]};
  };
  "/api/v1/crystal/cameras/runtime/register": {
    post: {"operationId":"register_runtime_api_v1_crystal_cameras_runtime_register_post","tags":["crystal"]};
  };
  "/api/v1/crystal/dataset-versions/{version_id}/export": {
    get: {"operationId":"export_native_version_api_v1_crystal_dataset_versions__version_id__export_get","tags":["crystal"]};
  };
  "/api/v1/crystal/dataset-versions/{version_id}/publish": {
    post: {"operationId":"publish_version_api_v1_crystal_dataset_versions__version_id__publish_post","tags":["crystal"]};
  };
  "/api/v1/crystal/datasets": {
    get: {"operationId":"list_datasets_api_v1_crystal_datasets_get","tags":["crystal"]};
    post: {"operationId":"create_dataset_api_v1_crystal_datasets_post","tags":["crystal"]};
  };
  "/api/v1/crystal/datasets/{dataset_id}": {
    delete: {"operationId":"delete_dataset_api_v1_crystal_datasets__dataset_id__delete","tags":["crystal"]};
    get: {"operationId":"get_dataset_api_v1_crystal_datasets__dataset_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/datasets/{dataset_id}/classes": {
    get: {"operationId":"list_classes_api_v1_crystal_datasets__dataset_id__classes_get","tags":["crystal"]};
    post: {"operationId":"add_class_api_v1_crystal_datasets__dataset_id__classes_post","tags":["crystal"]};
  };
  "/api/v1/crystal/datasets/{dataset_id}/import": {
    post: {"operationId":"import_native_dataset_api_v1_crystal_datasets__dataset_id__import_post","tags":["crystal"]};
  };
  "/api/v1/crystal/datasets/{dataset_id}/items": {
    get: {"operationId":"list_items_api_v1_crystal_datasets__dataset_id__items_get","tags":["crystal"]};
    post: {"operationId":"add_item_api_v1_crystal_datasets__dataset_id__items_post","tags":["crystal"]};
  };
  "/api/v1/crystal/datasets/{dataset_id}/versions": {
    get: {"operationId":"list_versions_api_v1_crystal_datasets__dataset_id__versions_get","tags":["crystal"]};
    post: {"operationId":"create_version_api_v1_crystal_datasets__dataset_id__versions_post","tags":["crystal"]};
  };
  "/api/v1/crystal/deployments": {
    get: {"operationId":"list_deployments_api_v1_crystal_deployments_get","tags":["crystal"]};
    post: {"operationId":"activate_deployment_api_v1_crystal_deployments_post","tags":["crystal"]};
  };
  "/api/v1/crystal/deployments/{deployment_id}/rollback": {
    post: {"operationId":"rollback_deployment_api_v1_crystal_deployments__deployment_id__rollback_post","tags":["crystal"]};
  };
  "/api/v1/crystal/industrial-deliveries/{delivery_id}/acknowledge": {
    post: {"operationId":"acknowledge_delivery_api_v1_crystal_industrial_deliveries__delivery_id__acknowledge_post","tags":["crystal"]};
  };
  "/api/v1/crystal/industrial-integrations": {
    get: {"operationId":"list_integrations_api_v1_crystal_industrial_integrations_get","tags":["crystal"]};
    post: {"operationId":"create_integration_api_v1_crystal_industrial_integrations_post","tags":["crystal"]};
  };
  "/api/v1/crystal/industrial-integrations/{integration_id}": {
    get: {"operationId":"get_integration_api_v1_crystal_industrial_integrations__integration_id__get","tags":["crystal"]};
    patch: {"operationId":"update_integration_api_v1_crystal_industrial_integrations__integration_id__patch","tags":["crystal"]};
  };
  "/api/v1/crystal/industrial-integrations/{integration_id}/deliveries": {
    get: {"operationId":"list_deliveries_api_v1_crystal_industrial_integrations__integration_id__deliveries_get","tags":["crystal"]};
  };
  "/api/v1/crystal/industrial-integrations/{integration_id}/deliveries/replay": {
    post: {"operationId":"replay_deliveries_api_v1_crystal_industrial_integrations__integration_id__deliveries_replay_post","tags":["crystal"]};
  };
  "/api/v1/crystal/industrial-integrations/{integration_id}/heartbeat": {
    post: {"operationId":"heartbeat_api_v1_crystal_industrial_integrations__integration_id__heartbeat_post","tags":["crystal"]};
  };
  "/api/v1/crystal/industrial-integrations/{integration_id}/test": {
    post: {"operationId":"test_integration_api_v1_crystal_industrial_integrations__integration_id__test_post","tags":["crystal"]};
  };
  "/api/v1/crystal/industrial-integrations/{integration_id}/trigger": {
    post: {"operationId":"trigger_inspection_api_v1_crystal_industrial_integrations__integration_id__trigger_post","tags":["crystal"]};
  };
  "/api/v1/crystal/industrial-integrations/{integration_id}/triggers": {
    get: {"operationId":"list_triggers_api_v1_crystal_industrial_integrations__integration_id__triggers_get","tags":["crystal"]};
  };
  "/api/v1/crystal/inspections": {
    get: {"operationId":"list_inspections_api_v1_crystal_inspections_get","tags":["crystal"]};
    post: {"operationId":"create_inspection_api_v1_crystal_inspections_post","tags":["crystal"]};
  };
  "/api/v1/crystal/inspections/{inspection_id}": {
    delete: {"operationId":"delete_inspection_api_v1_crystal_inspections__inspection_id__delete","tags":["crystal"]};
    get: {"operationId":"get_inspection_api_v1_crystal_inspections__inspection_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/inspections/{inspection_id}/evidence": {
    get: {"operationId":"get_inspection_evidence_api_v1_crystal_inspections__inspection_id__evidence_get","tags":["crystal"]};
  };
  "/api/v1/crystal/inspections/{inspection_id}/result": {
    get: {"operationId":"get_inspection_result_api_v1_crystal_inspections__inspection_id__result_get","tags":["crystal"]};
  };
  "/api/v1/crystal/inspections/evidence/cleanup": {
    post: {"operationId":"cleanup_inspection_evidence_api_v1_crystal_inspections_evidence_cleanup_post","tags":["crystal"]};
  };
  "/api/v1/crystal/inspections/history": {
    get: {"operationId":"inspection_history_api_v1_crystal_inspections_history_get","tags":["crystal"]};
  };
  "/api/v1/crystal/model-versions/{version_id}": {
    delete: {"operationId":"delete_model_version_api_v1_crystal_model_versions__version_id__delete","tags":["crystal"]};
  };
  "/api/v1/crystal/model-versions/{version_id}/approve": {
    post: {"operationId":"approve_model_version_api_v1_crystal_model_versions__version_id__approve_post","tags":["crystal"]};
  };
  "/api/v1/crystal/model-versions/{version_id}/archive": {
    post: {"operationId":"archive_model_version_api_v1_crystal_model_versions__version_id__archive_post","tags":["crystal"]};
  };
  "/api/v1/crystal/model-versions/{version_id}/evaluation": {
    get: {"operationId":"get_model_version_evaluation_api_v1_crystal_model_versions__version_id__evaluation_get","tags":["crystal"]};
    post: {"operationId":"record_model_version_evaluation_endpoint_api_v1_crystal_model_versions__version_id__evaluation_post","tags":["crystal"]};
  };
  "/api/v1/crystal/model-versions/{version_id}/validate": {
    post: {"operationId":"validate_model_version_api_v1_crystal_model_versions__version_id__validate_post","tags":["crystal"]};
  };
  "/api/v1/crystal/model-versions/compare/{candidate_id}/to/{parent_id}": {
    get: {"operationId":"compare_model_versions_api_v1_crystal_model_versions_compare__candidate_id__to__parent_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/models": {
    get: {"operationId":"list_models_api_v1_crystal_models_get","tags":["crystal"]};
    post: {"operationId":"create_model_api_v1_crystal_models_post","tags":["crystal"]};
  };
  "/api/v1/crystal/models/{model_id}": {
    delete: {"operationId":"delete_model_api_v1_crystal_models__model_id__delete","tags":["crystal"]};
    get: {"operationId":"get_model_api_v1_crystal_models__model_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/models/{model_id}/versions": {
    get: {"operationId":"list_model_versions_api_v1_crystal_models__model_id__versions_get","tags":["crystal"]};
    post: {"operationId":"upload_model_version_api_v1_crystal_models__model_id__versions_post","tags":["crystal"]};
  };
  "/api/v1/crystal/overview": {
    get: {"operationId":"get_crystal_overview_api_v1_crystal_overview_get","tags":["crystal"]};
  };
  "/api/v1/crystal/production-readiness": {
    get: {"operationId":"get_crystal_production_readiness_api_v1_crystal_production_readiness_get","tags":["crystal"]};
  };
  "/api/v1/crystal/recipe-versions/{version_id}": {
    get: {"operationId":"get_version_api_v1_crystal_recipe_versions__version_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/recipe-versions/{version_id}/publish": {
    post: {"operationId":"publish_version_api_v1_crystal_recipe_versions__version_id__publish_post","tags":["crystal"]};
  };
  "/api/v1/crystal/recipe-versions/{version_id}/test": {
    post: {"operationId":"test_version_api_v1_crystal_recipe_versions__version_id__test_post","tags":["crystal"]};
  };
  "/api/v1/crystal/recipes": {
    get: {"operationId":"list_recipes_api_v1_crystal_recipes_get","tags":["crystal"]};
    post: {"operationId":"create_recipe_api_v1_crystal_recipes_post","tags":["crystal"]};
  };
  "/api/v1/crystal/recipes/{recipe_id}": {
    delete: {"operationId":"delete_recipe_api_v1_crystal_recipes__recipe_id__delete","tags":["crystal"]};
    get: {"operationId":"get_recipe_api_v1_crystal_recipes__recipe_id__get","tags":["crystal"]};
    patch: {"operationId":"update_recipe_api_v1_crystal_recipes__recipe_id__patch","tags":["crystal"]};
  };
  "/api/v1/crystal/recipes/{recipe_id}/versions": {
    get: {"operationId":"list_versions_api_v1_crystal_recipes__recipe_id__versions_get","tags":["crystal"]};
    post: {"operationId":"create_version_api_v1_crystal_recipes__recipe_id__versions_post","tags":["crystal"]};
  };
  "/api/v1/crystal/robotics/configurations": {
    get: {"operationId":"list_configurations_api_v1_crystal_robotics_configurations_get","tags":["crystal"]};
    post: {"operationId":"create_configuration_api_v1_crystal_robotics_configurations_post","tags":["crystal"]};
  };
  "/api/v1/crystal/robotics/configurations/{configuration_id}": {
    get: {"operationId":"get_configuration_api_v1_crystal_robotics_configurations__configuration_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/robotics/jobs": {
    get: {"operationId":"list_jobs_api_v1_crystal_robotics_jobs_get","tags":["crystal"]};
    post: {"operationId":"create_job_api_v1_crystal_robotics_jobs_post","tags":["crystal"]};
  };
  "/api/v1/crystal/robotics/jobs/{job_id}": {
    get: {"operationId":"get_job_api_v1_crystal_robotics_jobs__job_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/robotics/jobs/{job_id}/cancel": {
    post: {"operationId":"cancel_job_api_v1_crystal_robotics_jobs__job_id__cancel_post","tags":["crystal"]};
  };
  "/api/v1/crystal/robotics/jobs/{job_id}/claim": {
    post: {"operationId":"claim_job_api_v1_crystal_robotics_jobs__job_id__claim_post","tags":["crystal"]};
  };
  "/api/v1/crystal/robotics/jobs/{job_id}/result": {
    get: {"operationId":"get_job_result_api_v1_crystal_robotics_jobs__job_id__result_get","tags":["crystal"]};
    post: {"operationId":"submit_result_api_v1_crystal_robotics_jobs__job_id__result_post","tags":["crystal"]};
  };
  "/api/v1/crystal/robotics/jobs/{job_id}/transition": {
    post: {"operationId":"transition_job_api_v1_crystal_robotics_jobs__job_id__transition_post","tags":["crystal"]};
  };
  "/api/v1/crystal/robotics/results/{result_id}": {
    get: {"operationId":"get_result_api_v1_crystal_robotics_results__result_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/stations": {
    get: {"operationId":"list_stations_api_v1_crystal_stations_get","tags":["crystal"]};
    post: {"operationId":"create_station_api_v1_crystal_stations_post","tags":["crystal"]};
  };
  "/api/v1/crystal/stations/{station_id}": {
    delete: {"operationId":"delete_station_api_v1_crystal_stations__station_id__delete","tags":["crystal"]};
    get: {"operationId":"get_station_api_v1_crystal_stations__station_id__get","tags":["crystal"]};
    patch: {"operationId":"update_station_api_v1_crystal_stations__station_id__patch","tags":["crystal"]};
  };
  "/api/v1/crystal/status": {
    get: {"operationId":"get_crystal_status_api_v1_crystal_status_get","tags":["crystal"]};
  };
  "/api/v1/crystal/training/checkpoints/eligible": {
    get: {"operationId":"list_eligible_checkpoints_api_v1_crystal_training_checkpoints_eligible_get","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs": {
    get: {"operationId":"list_jobs_api_v1_crystal_training_jobs_get","tags":["crystal"]};
    post: {"operationId":"create_job_api_v1_crystal_training_jobs_post","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs/{job_id}": {
    delete: {"operationId":"delete_job_api_v1_crystal_training_jobs__job_id__delete","tags":["crystal"]};
    get: {"operationId":"get_job_api_v1_crystal_training_jobs__job_id__get","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs/{job_id}/cancel": {
    post: {"operationId":"cancel_job_api_v1_crystal_training_jobs__job_id__cancel_post","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs/{job_id}/export": {
    get: {"operationId":"export_job_api_v1_crystal_training_jobs__job_id__export_get","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs/{job_id}/import": {
    post: {"operationId":"import_external_training_api_v1_crystal_training_jobs__job_id__import_post","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs/{job_id}/import-complete": {
    post: {"operationId":"import_external_training_api_v1_crystal_training_jobs__job_id__import_complete_post","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs/{job_id}/notebook": {
    get: {"operationId":"download_training_notebook_api_v1_crystal_training_jobs__job_id__notebook_get","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs/{job_id}/package": {
    get: {"operationId":"download_training_package_api_v1_crystal_training_jobs__job_id__package_get","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs/{job_id}/remote-artifacts": {
    get: {"operationId":"download_remote_artifacts_api_v1_crystal_training_jobs__job_id__remote_artifacts_get","tags":["crystal"]};
  };
  "/api/v1/crystal/training/jobs/{job_id}/remote-status": {
    get: {"operationId":"get_remote_status_api_v1_crystal_training_jobs__job_id__remote_status_get","tags":["crystal"]};
  };
  "/api/v1/dev/services": {
    get: {"operationId":"list_dev_services_api_v1_dev_services_get","tags":["dev"]};
  };
  "/api/v1/dev/services/{service}/start": {
    post: {"operationId":"start_dev_service_api_v1_dev_services__service__start_post","tags":["dev"]};
  };
  "/api/v1/dev/services/{service}/stop": {
    post: {"operationId":"stop_dev_service_api_v1_dev_services__service__stop_post","tags":["dev"]};
  };
  "/api/v1/dev/workers": {
    get: {"operationId":"list_dev_workers_api_v1_dev_workers_get","tags":["dev"]};
  };
  "/api/v1/dev/workers/{profile}/{action}": {
    post: {"operationId":"manage_dev_worker_api_v1_dev_workers__profile___action__post","tags":["dev"]};
  };
  "/api/v1/integrations/api-keys": {
    get: {"operationId":"list_api_keys_api_v1_integrations_api_keys_get","tags":["integrations"]};
    post: {"operationId":"create_api_key_api_v1_integrations_api_keys_post","tags":["integrations"]};
  };
  "/api/v1/integrations/api-keys/{api_key_id}": {
    delete: {"operationId":"revoke_api_key_api_v1_integrations_api_keys__api_key_id__delete","tags":["integrations"]};
  };
  "/api/v1/integrations/api-keys/{api_key_id}/rotate": {
    post: {"operationId":"rotate_api_key_api_v1_integrations_api_keys__api_key_id__rotate_post","tags":["integrations"]};
  };
  "/api/v1/integrations/webhooks": {
    get: {"operationId":"list_webhooks_api_v1_integrations_webhooks_get","tags":["integrations"]};
    post: {"operationId":"create_webhook_api_v1_integrations_webhooks_post","tags":["integrations"]};
  };
  "/api/v1/integrations/webhooks/{webhook_id}": {
    delete: {"operationId":"delete_webhook_api_v1_integrations_webhooks__webhook_id__delete","tags":["integrations"]};
    patch: {"operationId":"update_webhook_api_v1_integrations_webhooks__webhook_id__patch","tags":["integrations"]};
  };
  "/api/v1/integrations/webhooks/{webhook_id}/test": {
    post: {"operationId":"test_webhook_api_v1_integrations_webhooks__webhook_id__test_post","tags":["integrations"]};
  };
  "/api/v1/mcp/admin/servers": {
    get: {"operationId":"get_configurations_api_v1_mcp_admin_servers_get","tags":["mcp"]};
  };
  "/api/v1/mcp/admin/servers/{name}": {
    delete: {"operationId":"delete_configuration_api_v1_mcp_admin_servers__name__delete","tags":["mcp"]};
    get: {"operationId":"get_configuration_api_v1_mcp_admin_servers__name__get","tags":["mcp"]};
    put: {"operationId":"put_configuration_api_v1_mcp_admin_servers__name__put","tags":["mcp"]};
  };
  "/api/v1/mcp/admin/servers/{name}/disable": {
    post: {"operationId":"disable_server_api_v1_mcp_admin_servers__name__disable_post","tags":["mcp"]};
  };
  "/api/v1/mcp/admin/servers/{name}/reset": {
    post: {"operationId":"reset_configuration_api_v1_mcp_admin_servers__name__reset_post","tags":["mcp"]};
  };
  "/api/v1/mcp/admin/servers/discover": {
    post: {"operationId":"discover_configuration_api_v1_mcp_admin_servers_discover_post","tags":["mcp"]};
  };
  "/api/v1/mcp/connections": {
    get: {"operationId":"list_connections_api_v1_mcp_connections_get","tags":["mcp"]};
    post: {"operationId":"connect_api_v1_mcp_connections_post","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}": {
    delete: {"operationId":"disconnect_api_v1_mcp_connections__cid__delete","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/activity": {
    get: {"operationId":"activity_api_v1_mcp_connections__cid__activity_get","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/activity/page": {
    get: {"operationId":"activity_page_api_v1_mcp_connections__cid__activity_page_get","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/credentials": {
    patch: {"operationId":"rotate_credentials_api_v1_mcp_connections__cid__credentials_patch","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/discover": {
    post: {"operationId":"discover_api_v1_mcp_connections__cid__discover_post","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/test": {
    post: {"operationId":"test_connection_api_v1_mcp_connections__cid__test_post","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/{cid}/tools": {
    put: {"operationId":"consent_api_v1_mcp_connections__cid__tools_put","tags":["mcp"]};
  };
  "/api/v1/mcp/connections/page": {
    get: {"operationId":"connection_page_api_v1_mcp_connections_page_get","tags":["mcp"]};
  };
  "/api/v1/mcp/servers": {
    get: {"operationId":"list_servers_api_v1_mcp_servers_get","tags":["mcp"]};
  };
  "/api/v1/observability/links": {
    get: {"operationId":"get_links_api_v1_observability_links_get","tags":["observability"]};
  };
  "/api/v1/observability/status": {
    get: {"operationId":"get_status_api_v1_observability_status_get","tags":["observability"]};
  };
  "/api/v1/organizations": {
    get: {"operationId":"list_organizations_api_v1_organizations_get","tags":["organizations"]};
    post: {"operationId":"create_organization_api_v1_organizations_post","tags":["organizations"]};
  };
  "/api/v1/organizations/{organization_id}": {
    get: {"operationId":"get_organization_api_v1_organizations__organization_id__get","tags":["organizations"]};
  };
  "/api/v1/organizations/{organization_id}/active": {
    patch: {"operationId":"update_organization_active_api_v1_organizations__organization_id__active_patch","tags":["organizations"]};
  };
  "/api/v1/organizations/{organization_id}/members": {
    get: {"operationId":"list_members_api_v1_organizations__organization_id__members_get","tags":["organizations"]};
    post: {"operationId":"add_member_api_v1_organizations__organization_id__members_post","tags":["organizations"]};
  };
  "/api/v1/organizations/{organization_id}/processing-policy": {
    patch: {"operationId":"update_processing_policy_api_v1_organizations__organization_id__processing_policy_patch","tags":["organizations"]};
  };
  "/api/v1/profile": {
    get: {"operationId":"get_profile_api_v1_profile_get","tags":["profile"]};
    put: {"operationId":"update_profile_api_v1_profile_put","tags":["profile"]};
  };
  "/api/v1/profile/avatar": {
    delete: {"operationId":"delete_avatar_api_v1_profile_avatar_delete","tags":["profile"]};
    post: {"operationId":"upload_avatar_api_v1_profile_avatar_post","tags":["profile"]};
  };
  "/api/v1/settings/config": {
    get: {"operationId":"get_config_settings_api_v1_settings_config_get","tags":["settings"]};
    put: {"operationId":"update_config_settings_api_v1_settings_config_put","tags":["settings"]};
  };
  "/api/v1/settings/database": {
    get: {"operationId":"list_database_settings_api_v1_settings_database_get","tags":["settings"]};
    post: {"operationId":"create_database_setting_api_v1_settings_database_post","tags":["settings"]};
  };
  "/api/v1/settings/database/{setting_id}": {
    delete: {"operationId":"delete_database_setting_api_v1_settings_database__setting_id__delete","tags":["settings"]};
    patch: {"operationId":"update_database_setting_api_v1_settings_database__setting_id__patch","tags":["settings"]};
  };
  "/api/v1/users/directory": {
    get: {"operationId":"list_directory_api_v1_users_directory_get","tags":["users"]};
  };
  "/api/v1/users/me": {
    get: {"operationId":"get_me_api_v1_users_me_get","tags":["users"]};
    patch: {"operationId":"update_me_api_v1_users_me_patch","tags":["users"]};
  };
  "/api/v1/users/me/password": {
    patch: {"operationId":"change_password_api_v1_users_me_password_patch","tags":["users"]};
  };
  "/api/v1/users/me/sessions": {
    get: {"operationId":"list_sessions_api_v1_users_me_sessions_get","tags":["users"]};
  };
  "/api/v1/users/me/sessions/{session_id}": {
    delete: {"operationId":"revoke_session_api_v1_users_me_sessions__session_id__delete","tags":["users"]};
  };
  "/health/live": {
    get: {"operationId":"live_health_live_get","tags":["health"]};
  };
  "/health/ready": {
    get: {"operationId":"ready_health_ready_get","tags":["health"]};
  };
  "/health/version": {
    get: {"operationId":"version_health_version_get","tags":["health"]};
  };
  "/health/workers": {
    get: {"operationId":"workers_health_workers_get","tags":["health"]};
  };
};

export type AdminPermissionsUpdate = {
    "crystal_role": "owner" | "editor" | "viewer" | null;
    "is_admin": boolean;
  };

export type AdminUserListResponse = {
    "items": Array<AdminUserResponse>;
    "page": number;
    "page_size": number;
    "total": number;
  };

export type AdminUserResponse = {
    "created_at": string;
    "crystal_role"?: "owner" | "editor" | "viewer" | null;
    "email": string;
    "full_name": string | null;
    "id": string;
    "is_active": boolean;
    "is_admin": boolean;
    "is_verified": boolean;
    "mfa_enabled": boolean;
    "roles": Array<string>;
  };

export type AdminUserStatusUpdate = {
    "is_active": boolean;
  };

export type AnomalyCalibrationMetadata = {
    "aggregation": "mean_squared_reconstruction_error" | "patch_feature_distance" | "student_teacher_discrepancy";
    "calibration_artifact_checksum": string;
    "calibration_dataset_checksum": string;
    "calibration_dataset_version_id": string;
    "dependency_versions": Record<string, string>;
    "method": string;
    "model_family": "crystal_conv_autoencoder" | "patchcore" | "efficientad";
    "model_version": string;
    "normalization_embedded"?: boolean;
    "preprocessing": AnomalyPreprocessing;
    "raw_high": number;
    "raw_low": number;
    "raw_score_direction": string;
    "sample_count": number;
    "schema_version"?: number;
    "score_semantics"?: string;
    "source_checkpoint_checksum": string;
    "split": "validation" | "calibration";
    "target_false_positive_rate": number;
    "threshold_normalized": number;
    "threshold_selection_method": string;
  };

export type AnomalyMetrics = {
    "image_auroc"?: number | null;
    "image_f1"?: number | null;
    "pixel_dice"?: number | null;
    "pixel_iou"?: number | null;
    "unavailable_reasons"?: Record<string, string>;
  };

export type AnomalyPreprocessing = {
    "color_order"?: string;
    "input_height": number;
    "input_range"?: string;
    "input_width": number;
    "interpolation"?: string;
    "mean"?: Array<unknown>;
    "resize"?: string;
    "std"?: Array<unknown>;
  };

export type AnomalySignature = {
    "calibration"?: AnomalyCalibrationMetadata | null;
    "input_name": string;
    "input_shape": Array<unknown>;
    "mean"?: Array<unknown>;
    "output_name": string;
    "output_shape"?: Array<unknown>;
    "preprocessing"?: string;
    "std"?: Array<unknown>;
    "task"?: string | null;
  };

export type AnomalyStage = {
    "artifacts": Array<StageArtifactReference>;
    "provider": string;
    "signature": AnomalySignature;
  };

export type ApiKeyCreateRequest = {
    "expires_at"?: string | null;
    "name": string;
    "rate_limit_per_minute"?: number;
    "scopes"?: Array<string>;
  };

export type ApiKeyCreateResponse = {
    "created_at": string;
    "expires_at": string | null;
    "id": string;
    "key_prefix": string;
    "last_used_at": string | null;
    "name": string;
    "plaintext_key": string;
    "rate_limit_per_minute": number;
    "revoked_at": string | null;
    "scopes": Array<string>;
  };

export type ApiKeyResponse = {
    "created_at": string;
    "expires_at": string | null;
    "id": string;
    "key_prefix": string;
    "last_used_at": string | null;
    "name": string;
    "rate_limit_per_minute": number;
    "revoked_at": string | null;
    "scopes": Array<string>;
  };

export type ApiKeyRotateRequest = {
    "expires_at"?: string | null;
    "rate_limit_per_minute"?: number;
  };

export type AuditLogResponse = {
    "action": string;
    "created_at": string;
    "id": string;
    "ip_address": string | null;
    "resource_id": string | null;
    "resource_type": string | null;
    "user_id": string | null;
  };

export type AuditPage = {
    "items": Array<AuditView>;
    "next_cursor"?: string | null;
  };

export type AuditView = {
    "action": string;
    "created_at": string;
    "metadata": Record<string, unknown>;
  };

export type AuthSessionResponse = {
    "user": AuthUserResponse;
  };

export type AuthUserResponse = {
    "email": string;
    "full_name": string | null;
    "id": string;
    "is_admin"?: boolean;
    "is_verified": boolean;
    "mfa_enabled"?: boolean;
  };

export type Body_add_item_api_v1_crystal_datasets__dataset_id__items_post = {
    "annotations"?: string;
    "file": string;
    "inspection_id"?: string | null;
    "sequence_key"?: string | null;
  };

export type Body_create_inspection_api_v1_crystal_inspections_post = {
    "batch_id"?: string | null;
    "deployment_id"?: string | null;
    "file": string;
    "idempotency_key"?: string | null;
    "industrial_sequence_id"?: string | null;
    "model_version_id": string;
    "product_id"?: string | null;
    "recipe_version_id"?: string | null;
    "rules"?: string;
    "station_id"?: string | null;
  };

export type Body_import_external_training_api_v1_crystal_training_jobs__job_id__import_complete_post = {
    "dataset_checksum": string;
    "evaluation": string;
    "file": string;
    "metadata"?: string | null;
    "model_id"?: string | null;
    "model_name"?: string | null;
    "version"?: string | null;
  };

export type Body_import_external_training_api_v1_crystal_training_jobs__job_id__import_post = {
    "dataset_checksum": string;
    "evaluation": string;
    "file": string;
    "metadata"?: string | null;
    "model_id"?: string | null;
    "model_name"?: string | null;
    "version"?: string | null;
  };

export type Body_import_native_dataset_api_v1_crystal_datasets__dataset_id__import_post = {
    "file": string;
    "license_metadata"?: string;
    "source_format": "mvtec" | "visa" | "mot" | "coco" | "yolo" | "classification" | "segmentation";
    "version": string;
  };

export type Body_test_version_api_v1_crystal_recipe_versions__version_id__test_post = {
    "file": string;
  };

export type Body_trigger_inspection_api_v1_crystal_industrial_integrations__integration_id__trigger_post = {
    "batch_id"?: string | null;
    "file": string;
    "product_id"?: string | null;
    "sequence_id": string;
  };

export type Body_upload_avatar_api_v1_profile_avatar_post = {
    "file": string;
  };

export type Body_upload_model_version_api_v1_crystal_models__model_id__versions_post = {
    "file": string;
    "format"?: string;
    "metadata"?: string;
    "version": string;
  };

export type CalibrationApproval = {
    "notes"?: string | null;
    "status"?: "approved" | "rejected";
  };

export type CalibrationCreate = {
    "camera_id"?: string | null;
    "geometry": CalibrationGeometry;
    "lens_id"?: string | null;
    "notes"?: string | null;
    "station_id": string;
    "uncertainty": CalibrationUncertainty;
    "version": string;
  };

export type CalibrationGeometry = {
    "distortion_coefficients"?: Array<number>;
    "focal_length_mm": number;
    "image_height_px": number;
    "image_width_px": number;
    "pixel_size_mm": number;
    "principal_point_px": Array<number>;
    "working_distance_mm": number;
  };

export type CalibrationRead = {
    "approval_notes"?: string | null;
    "approved_at"?: string | null;
    "approved_by_id"?: string | null;
    "camera_id"?: string | null;
    "checksum": string;
    "created_at": string;
    "created_by_id": string;
    "geometry": Record<string, unknown>;
    "id": string;
    "lens_id"?: string | null;
    "notes"?: string | null;
    "station_id": string;
    "status": string;
    "uncertainty": Record<string, unknown>;
    "updated_at": string;
    "version": string;
  };

export type CalibrationReference = {
    "calibration_checksum"?: string | null;
    "calibration_version_id": string;
    "camera_id"?: string | null;
    "checksum"?: string | null;
    "id"?: string | null;
    "lens_id"?: string | null;
    "station_id"?: string | null;
  };

export type CalibrationUncertainty = {
    "angular_deg": number;
    "coverage_probability": number;
    "scale_factor": number;
    "translation_mm": number;
  };

export type CameraCreate = {
    "name": string;
    "source_config"?: Record<string, unknown>;
    "source_type": CameraSourceType;
    "station_id": string;
  };

export type CameraHealthResponse = {
    "camera_id": string;
    "last_heartbeat_at": string | null;
    "latest_frame_number"?: number | null;
    "latest_result"?: RuntimeEventResult | null;
    "metrics": Record<string, unknown>;
    "preview_matches_result"?: boolean;
    "stale": boolean;
    "status": string;
  };

export type CameraIntrinsicsSnapshot = {
    "cx_px": number;
    "cy_px": number;
    "distortion_coefficients"?: Array<number>;
    "fx_px": number;
    "fy_px": number;
    "image_height_px": number;
    "image_width_px": number;
  };

export type CameraResponse = {
    "created_at": string;
    "id": string;
    "last_heartbeat_at": string | null;
    "name": string;
    "preview_updated_at": string | null;
    "source_config_json": Record<string, unknown>;
    "source_type": CameraSourceType;
    "station_id": string;
    "status": string;
    "updated_at": string;
  };

export type CameraSourceType = "mp4" | "usb" | "rtsp";

export type CameraStatus = "active" | "inactive" | "offline" | "error";

export type CameraUpdate = {
    "name"?: string | null;
    "source_config"?: Record<string, unknown> | null;
    "source_type"?: CameraSourceType | null;
    "station_id"?: string | null;
    "status"?: CameraStatus | null;
  };

export type ClassificationMetrics = {
    "accuracy": number;
    "macro_f1": number;
    "sample_count": number;
  };

export type ConfigEntryResponse = {
    "description"?: string | null;
    "is_custom"?: boolean;
    "is_secret"?: boolean;
    "key": string;
    "requires_restart"?: boolean;
    "value": string;
    "value_type": string;
  };

export type ConfigEntryUpdate = {
    "key": string;
    "value"?: string;
  };

export type ConfigSettingsResponse = {
    "items": Array<ConfigEntryResponse>;
  };

export type ConfigSettingsUpdateRequest = {
    "items": Array<ConfigEntryUpdate>;
  };

export type ConnectionPage = {
    "items": Array<ConnectionView>;
    "next_cursor"?: string | null;
  };

export type ConnectionView = {
    "available": boolean;
    "discovered_at": string | null;
    "error_code"?: string | null;
    "generation": number;
    "granted_scopes"?: Array<string>;
    "id": string;
    "label"?: string | null;
    "last_checked_at": string | null;
    "owner_scope"?: "personal" | "organization";
    "server_name": string;
    "status": string;
    "tools": Array<ToolView>;
  };

export type ConnectRequest = {
    "bearer_token"?: string | null;
    "label"?: string | null;
    "reconnect_connection_id"?: string | null;
    "server_name": string;
  };

export type CredentialUpdateRequest = {
    "bearer_token"?: string | null;
  };

export type CrystalModelCreate = {
    "description"?: string | null;
    "license"?: Record<string, unknown>;
    "name": string;
    "task_type"?: "object_detection" | "anomaly" | "segmentation" | "classification";
  };

export type CrystalModelDetailResponse = {
    "created_at": string;
    "created_by_id": string;
    "description": string | null;
    "id": string;
    "license_json"?: Record<string, unknown>;
    "name": string;
    "task_type": string;
    "updated_at": string;
    "versions"?: Array<CrystalModelVersionResponse>;
  };

export type CrystalModelResponse = {
    "created_at": string;
    "created_by_id": string;
    "description": string | null;
    "id": string;
    "license_json"?: Record<string, unknown>;
    "name": string;
    "task_type": string;
    "updated_at": string;
  };

export type CrystalModelVersionResponse = {
    "approved_at": string | null;
    "approved_by_id": string | null;
    "checkpoint_checksum"?: string | null;
    "checkpoint_format"?: string | null;
    "checkpoint_metadata_json"?: Record<string, unknown>;
    "checkpoint_size_bytes"?: number | null;
    "checkpoint_storage_key"?: string | null;
    "checksum": string;
    "created_at": string;
    "created_by_id": string;
    "evaluation_evidence_kind"?: string | null;
    "evaluation_promotion_approved"?: boolean | null;
    "evaluation_report_checksum"?: string | null;
    "format": string;
    "id": string;
    "is_inference_only"?: boolean;
    "metadata_json": Record<string, unknown>;
    "model_id": string;
    "provenance_json"?: Record<string, unknown>;
    "status": string;
    "storage_key": string;
    "updated_at": string;
    "validation_error": string | null;
    "version": string;
  };

export type CrystalModuleResponse = {
    "available": boolean;
    "eligible_for_production"?: boolean;
    "key": "stations" | "cameras" | "recipes" | "inspections" | "datasets" | "training" | "analytics" | "robotics";
    "providers"?: Record<string, TrainingProviderCapabilityResponse> | null;
    "reason"?: string | null;
    "state"?: "available" | "degraded" | "disabled" | "unvalidated";
  };

export type CrystalOverviewResponse = {
    "modules": Array<CrystalModuleResponse>;
    "role": "owner" | "editor" | "viewer";
  };

export type CrystalStatusResponse = {
    "status": string;
  };

export type DatabaseSettingCreate = {
    "description"?: string | null;
    "key": string;
    "value"?: string;
  };

export type DatabaseSettingResponse = {
    "description": string | null;
    "id": string;
    "key": string;
    "updated_at": string;
    "value": string;
  };

export type DatabaseSettingUpdate = {
    "description"?: string | null;
    "value"?: string;
  };

export type DatasetClassCreate = {
    "class_id": number;
    "color"?: string | null;
    "name": string;
  };

export type DatasetClassResponse = {
    "class_id": number;
    "color": string | null;
    "created_at": string;
    "dataset_id": string;
    "id": string;
    "name": string;
  };

export type DatasetCreate = {
    "description"?: string | null;
    "license"?: Record<string, unknown>;
    "name": string;
  };

export type DatasetItemResponse = {
    "annotation_format": string;
    "annotations_json": Array<Record<string, unknown>>;
    "checksum": string;
    "content_type": string;
    "created_at": string;
    "created_by_id": string;
    "dataset_id": string;
    "filename": string;
    "height": number | null;
    "id": string;
    "inspection_id": string | null;
    "sequence_key": string | null;
    "size_bytes": number;
    "split": string | null;
    "storage_key": string;
    "width": number | null;
  };

export type DatasetResponse = {
    "created_at": string;
    "created_by_id": string;
    "description": string | null;
    "id": string;
    "license_json"?: Record<string, unknown>;
    "name": string;
    "updated_at": string;
  };

export type DatasetVersionCreate = {
    "seed"?: number;
    "split_policy"?: "group_hash" | "preserve_source";
    "test_ratio"?: number;
    "train_ratio"?: number;
    "validation_ratio"?: number;
    "version": string;
  };

export type DatasetVersionResponse = {
    "checksum": string;
    "created_at": string;
    "created_by_id": string;
    "dataset_id": string;
    "id": string;
    "manifest_json": Record<string, unknown>;
    "published_at": string | null;
    "published_by_id": string | null;
    "status": string;
    "test_count": number;
    "train_count": number;
    "validation_count": number;
    "validation_error": string | null;
    "version": string;
  };

export type DeploymentCreate = {
    "recipe_version_id": string;
    "station_id": string;
  };

export type DeploymentResponse = {
    "activated_at": string;
    "activated_by_id": string;
    "id": string;
    "previous_recipe_version_id": string | null;
    "recipe_version_id": string;
    "rolled_back_at": string | null;
    "station_id": string;
    "status": string;
  };

export type DetectionMetrics = {
    "ap50": number;
    "fn": number;
    "fp": number;
    "precision": number;
    "recall": number;
    "tp": number;
  };

export type DevServiceList = {
    "services": Array<DevServiceStatus>;
  };

export type DevServiceStatus = {
    "service": string;
    "status": "stopped" | "starting" | "healthy" | "stopping" | "error";
  };

export type DevWorkerList = {
    "workers": Array<DevWorkerStatus>;
  };

export type DevWorkerStatus = {
    "profile": string;
    "queue_depth": number;
    "status": "stopped" | "starting" | "healthy" | "error";
  };

export type DiscoveredTool = {
    "approved"?: boolean;
    "description": string;
    "fingerprint"?: string | null;
    "input_schema": Record<string, unknown>;
    "name": string;
    "output_schema"?: Record<string, unknown> | null;
  };

export type EligibleCheckpoint = {
    "base_model": "yolo11n.pt" | "yolo11s.pt" | "yolo11m.pt" | "yolo11l.pt" | "yolo11x.pt" | "yolo26n.pt" | "yolo26s.pt" | "yolo26m.pt" | "yolo26l.pt" | "yolo26x.pt" | "crystal_conv_autoencoder" | "efficientad" | "patchcore" | string | string;
    "checkpoint_checksum": string;
    "checkpoint_format": string;
    "model_id": string;
    "model_name": string;
    "model_task_type": string;
    "task_compatible"?: boolean;
    "version": string;
    "version_id": string;
  };

export type EligibleCheckpointsResponse = {
    "items": Array<EligibleCheckpoint>;
  };

export type EvaluationArtifactLink = {
    "dataset_checksum": string;
    "dataset_version_id": string;
    "model_checksum": string;
    "model_version_id": string;
    "seed"?: number;
    "split"?: string;
    "task_type": "detection" | "classification" | "anomaly" | "semantic_segmentation" | "instance_segmentation" | "mot_tracking";
  };

export type EvaluationJobRequest = {
    "evidence_kind"?: "software_test_fixture" | "held_out_evaluation";
    "inputs"?: Record<string, unknown>;
    "link": EvaluationArtifactLink;
    "policy"?: PromotionPolicy | null;
  };

export type EvaluationOutcomeResponse = {
    "promotion"?: PromotionDecision | null;
    "report": EvaluationReport;
  };

export type EvaluationReport = {
    "anomaly"?: AnomalyMetrics | null;
    "classification"?: ClassificationMetrics | null;
    "detection"?: DetectionMetrics | null;
    "evidence_kind"?: "software_test_fixture" | "held_out_evaluation";
    "link": EvaluationArtifactLink;
    "manufacturing_accuracy_proof"?: boolean;
    "metadata"?: Record<string, unknown>;
    "operational": OperationalErrorRates;
    "report_checksum": string;
    "segmentation"?: SegmentationMetrics | null;
    "tracking"?: TrackingMetrics | null;
  };

export type ExecutionStatus = "QUEUED" | "RUNNING" | "COMPLETED" | "FAILED";

export type ForgotPasswordRequest = {
    "email": string;
  };

export type GenericMessageResponse = {
    "detail": string;
  };

export type HTTPValidationError = {
    "detail"?: Array<ValidationError>;
  };

export type IndustrialBrokerAckRequest = {
    "broker_message_id": string;
    "qos"?: number;
  };

export type IndustrialConnectionReportRequest = {
    "connected"?: boolean;
    "detail"?: string | null;
    "error_type"?: string | null;
    "heartbeat"?: boolean;
    "protocol"?: string;
  };

export type IndustrialDeliveryFailureRequest = {
    "attempt_number": number;
    "error_type": string;
  };

export type IndustrialDeliveryResponse = {
    "ack_reason"?: string | null;
    "ack_source"?: "manual" | "downstream" | null;
    "acknowledged_at": string | null;
    "acknowledged_by_id"?: string | null;
    "attempt_count": number;
    "broker_acked_at"?: string | null;
    "broker_message_id"?: string | null;
    "created_at": string;
    "delivered_at": string | null;
    "delivery_key": string;
    "id": string;
    "last_error": string | null;
    "next_attempt_at": string | null;
    "payload_json": Record<string, unknown>;
    "status": string;
    "trigger_id": string;
  };

export type IndustrialDownstreamAckRequest = {
    "product_id"?: string | null;
    "sequence_id": string;
  };

export type IndustrialIntegrationCreate = {
    "certificate_pem"?: string | null;
    "credentials"?: Record<string, string>;
    "endpoint": string;
    "handshake"?: Record<string, unknown>;
    "name": string;
    "node_mappings"?: Record<string, string>;
    "protocol": string;
    "station_id"?: string | null;
    "timeout_settings"?: Record<string, unknown>;
  };

export type IndustrialIntegrationResponse = {
    "capability_json"?: Record<string, unknown>;
    "created_at": string;
    "created_by_id": string;
    "endpoint": string;
    "handshake_json": Record<string, unknown>;
    "id": string;
    "last_error": string | null;
    "last_heartbeat_at": string | null;
    "last_report_at": string | null;
    "last_tested_at": string | null;
    "name": string;
    "node_mappings_json": Record<string, string>;
    "protocol": string;
    "station_id": string | null;
    "status": string;
    "timeout_settings_json": Record<string, unknown>;
    "updated_at": string;
  };

export type IndustrialIntegrationUpdate = {
    "certificate_pem"?: string | null;
    "credentials"?: Record<string, string> | null;
    "endpoint"?: string | null;
    "handshake"?: Record<string, unknown> | null;
    "name"?: string | null;
    "node_mappings"?: Record<string, string> | null;
    "station_id"?: string | null;
    "timeout_settings"?: Record<string, unknown> | null;
  };

export type IndustrialManualAckRequest = {
    "reason": string;
  };

export type IndustrialPendingDelivery = {
    "attempt_count"?: number;
    "delivery_key": string;
    "id": string;
    "payload_json": Record<string, unknown>;
    "product_id"?: string | null;
    "result_topic": string;
    "sequence_id": string;
  };

export type IndustrialRuntimeConfigResponse = {
    "allow_insecure_simulation"?: boolean;
    "allowed_hosts"?: Array<string>;
    "ca_pem"?: string | null;
    "client_cert_pem"?: string | null;
    "client_key_pem"?: string | null;
    "credentials"?: Record<string, string>;
    "endpoint": string;
    "heartbeat_interval_seconds": number;
    "integration_id": string;
    "max_payload_bytes": number;
    "poll_interval_seconds": number;
    "qos": Record<string, number>;
    "reconnect": Record<string, number | number>;
    "station_id"?: string | null;
    "topics": Record<string, string>;
    "trigger_expiry_seconds": number;
  };

export type IndustrialRuntimeTriggerRequest = {
    "acquisition_ended_at"?: string | null;
    "acquisition_started_at"?: string | null;
    "batch_id"?: string | null;
    "camera_id"?: string | null;
    "captured_at"?: string | null;
    "content_type"?: string | null;
    "expires_at"?: string | null;
    "filename"?: string | null;
    "frame_number"?: number | null;
    "image_base64"?: string | null;
    "issued_at"?: string | null;
    "product_id"?: string | null;
    "schema_version"?: string;
    "sequence_id": string;
    "source_generation"?: number | null;
  };

export type IndustrialTriggerResponse = {
    "batch_id": string | null;
    "created_at": string;
    "error_message": string | null;
    "expires_at"?: string | null;
    "id": string;
    "inspection_id": string | null;
    "integration_id": string;
    "product_id": string | null;
    "sequence_id": string;
    "status": string;
  };

export type InspectionAnalyticsResponse = {
    "accepted_count": number;
    "average_inference_ms"?: number | null;
    "bucket": "hour" | "day";
    "counts": InspectionDispositionCounts;
    "excluded_error_count": number;
    "excluded_review_count": number;
    "first_pass_yield_supported"?: boolean;
    "metric_formula"?: string;
    "metric_name"?: string;
    "operational_yield"?: number | null;
    "operational_yield_pct"?: number | null;
    "recent_attention"?: Array<InspectionStatusResponse>;
    "rejected_count": number;
    "series"?: Array<YieldBucket>;
    "station_id"?: string | null;
    "timezone": string;
    "window_end": string;
    "window_start": string;
  };

export type InspectionDecision = "PASS" | "FAIL" | "REVIEW" | "ERROR";

export type InspectionDispositionCounts = {
    "completed": number;
    "error": number;
    "failed": number;
    "passed": number;
    "pending": number;
    "review": number;
    "total": number;
  };

export type InspectionEvidence = {
    "checksum": string;
    "content_type"?: string;
    "original_filename"?: string;
    "size_bytes"?: number;
    "storage_key": string;
  };

export type InspectionHistoryResponse = {
    "items": Array<InspectionStatusResponse>;
    "next_cursor"?: string | null;
    "total": number;
  };

export type InspectionLineageContract = {
    "attempt_generation"?: number | null;
    "contract_version"?: string | null;
    "model_checksum"?: string | null;
    "model_id"?: string | null;
    "model_version"?: string | null;
    "model_version_id"?: string | null;
    "recipe_checksum"?: string | null;
    "recipe_version_id"?: string | null;
    "stages"?: Array<StageResultContract>;
    "transforms"?: Array<StageTransformContract>;
  };

export type InspectionResultResponse = {
    "artifacts"?: Array<StageArtifactReferenceContract>;
    "attempt_generation"?: number | null;
    "calibration_checksum"?: string | null;
    "calibration_version_id"?: string | null;
    "calibrations"?: Array<StageCalibrationReferenceContract>;
    "contract_version"?: string | null;
    "decision": InspectionDecision;
    "detections"?: Array<RuntimeDetection>;
    "end_to_end_latency_ms"?: number | null;
    "inference_latency_ms"?: number | null;
    "inspection_id": string;
    "lineage"?: InspectionLineageContract;
    "model_checksum"?: string | null;
    "model_version_id"?: string | null;
    "recipe_checksum"?: string | null;
    "recipe_version_id"?: string | null;
    "rule_results"?: Array<RuleResultContract>;
    "stage_results"?: Array<StageResultContract>;
    "transforms"?: Array<StageTransformContract>;
  };

export type InspectionRuleSchema = {
    "decision_on_fail"?: "FAIL" | "REVIEW";
    "expected_count"?: number | null;
    "expected_text"?: string | null;
    "label"?: string | null;
    "max_anomaly_score"?: number | null;
    "max_count"?: number | null;
    "max_mask_area_px"?: number | null;
    "measurement_name"?: string | null;
    "min_confidence"?: number;
    "nominal"?: number | null;
    "rule_type": "object_presence" | "object_absence" | "object_count" | "confidence_threshold" | "max_defects" | "anomaly_threshold" | "mask_area_limit" | "dimension_tolerance" | "text_validation";
    "text_pattern"?: string | null;
    "tolerance"?: number | null;
  };

export type InspectionStatusResponse = {
    "attempt_count"?: number;
    "batch_id"?: string | null;
    "completed_at"?: string | null;
    "created_at": string;
    "decision"?: InspectionDecision | null;
    "deployment_id"?: string | null;
    "end_to_end_latency_ms"?: number | null;
    "error_code"?: string | null;
    "error_message"?: string | null;
    "evidence": InspectionEvidence;
    "id": string;
    "industrial_sequence_id"?: string | null;
    "inference_latency_ms"?: number | null;
    "max_attempts"?: number;
    "model_version"?: string | null;
    "model_version_id": string;
    "product_id"?: string | null;
    "recipe_version_id"?: string | null;
    "started_at"?: string | null;
    "station_id"?: string | null;
    "status": string;
    "updated_at"?: string | null;
  };

export type MeasurementOutputContract = {
    "calibration_checksum": string;
    "calibration_version": string;
    "calibration_version_id": string;
    "camera_id"?: string | null;
    "coverage_probability": number;
    "lens_id"?: string | null;
    "method": "point_distance" | "edge_length";
    "points_px": Array<Array<number>>;
    "roi": Array<number>;
    "station_id": string;
    "uncertainty": number;
    "unit": "mm" | "cm" | "m";
    "value": number;
  };

export type MeasurementROI = {
    "x1": number;
    "x2": number;
    "y1": number;
    "y2": number;
  };

export type MeasurementStage = {
    "calibration": CalibrationReference;
    "provider": string;
    "request": MeasurementStageRequest;
  };

export type MeasurementStageRequest = {
    "method"?: "point_distance" | "edge_length";
    "points": Array<unknown>;
    "roi": MeasurementROI;
    "unit"?: "mm" | "cm" | "m";
  };

export type MetricComparison = {
    "candidate_value"?: number | null;
    "delta"?: number | null;
    "improved"?: boolean | null;
    "metric": string;
    "parent_value"?: number | null;
  };

export type MetricsResponse = {
    "active_users": number;
    "total_notifications": number;
    "total_users": number;
    "verified_users": number;
  };

export type MfaDisableRequest = {
    "code": string;
  };

export type MfaEnableResponse = {
    "provisioning_uri": string;
    "secret": string;
  };

export type MfaVerifyRequest = {
    "code": string;
  };

export type ModelComparisonResponse = {
    "candidate_promotion"?: PromotionDecision | null;
    "candidate_report"?: EvaluationReport | null;
    "candidate_version_id": string;
    "comparisons"?: Array<MetricComparison>;
    "dataset_version_id": string;
    "parent_promotion"?: PromotionDecision | null;
    "parent_report"?: EvaluationReport | null;
    "parent_version_id": string;
  };

export type ObservabilityDashboards = {
    "api": ObservabilityToolLink;
    "application_overview": ObservabilityToolLink;
    "cache": ObservabilityToolLink;
    "database": ObservabilityToolLink;
    "errors": ObservabilityToolLink;
    "frontend": ObservabilityToolLink;
    "scheduled_tasks": ObservabilityToolLink;
    "workers": ObservabilityToolLink;
  };

export type ObservabilityLinks = {
    "dashboards": ObservabilityDashboards;
    "grafana_base_url": ObservabilityToolLink;
    "prometheus_url": ObservabilityToolLink;
    "tempo_explore_url": ObservabilityToolLink;
  };

export type ObservabilityStatus = {
    "api": ObservabilityStatusItem;
    "background_jobs": ObservabilityStatusItem;
    "cache": ObservabilityStatusItem;
    "database": ObservabilityStatusItem;
    "error_rate": ObservabilityStatusItem;
    "frontend": ObservabilityStatusItem;
    "grafana": ObservabilityStatusItem;
    "prometheus": ObservabilityStatusItem;
    "request_latency": ObservabilityStatusItem;
    "tempo": ObservabilityStatusItem;
    "workers": ObservabilityStatusItem;
  };

export type ObservabilityStatusItem = {
    "detail": string;
    "last_checked_at"?: string | null;
    "queue_depth"?: number | null;
    "status": "healthy" | "degraded" | "down" | "unknown" | "not_configured";
    "url"?: string | null;
    "value"?: string | null;
  };

export type ObservabilityToolLink = {
    "allowed": boolean;
    "configured": boolean;
    "url": string | null;
  };

export type OCROutputContract = {
    "accepted": boolean;
    "confidence": number;
    "confidence_threshold": number;
    "engine"?: string;
    "engine_version": string;
    "language": string;
    "text": string;
    "words"?: Array<OCRWordContract>;
  };

export type OCRStage = {
    "options"?: OCRStageOptions;
    "provider": string;
  };

export type OCRStageOptions = {
    "confidence_threshold"?: number;
    "language"?: string;
    "max_image_bytes"?: number;
    "max_output_bytes"?: number;
    "timeout_seconds"?: number;
  };

export type OCRWordContract = {
    "bbox": Array<number>;
    "block_num"?: number;
    "confidence": number;
    "line_num"?: number;
    "page_num"?: number;
    "par_num"?: number;
    "text": string;
  };

export type OperationalErrorRates = {
    "false_accept_rate"?: number | null;
    "false_accepts": number;
    "false_reject_rate"?: number | null;
    "false_rejects": number;
    "true_accepts": number;
    "true_rejects": number;
  };

export type OrganizationActiveUpdate = {
    "is_active": boolean;
  };

export type OrganizationCreate = {
    "name": string;
    "slug": string;
  };

export type OrganizationMemberCreate = {
    "role"?: "admin" | "member";
    "user_id": string;
  };

export type OrganizationMemberResponse = {
    "active"?: boolean;
    "email": string;
    "full_name": string | null;
    "role": "owner" | "admin" | "member";
    "user_id": string;
  };

export type OrganizationPolicyUpdate = {
    "processing_policy": "local_only" | "hybrid" | "cloud_allowed";
  };

export type OrganizationResponse = {
    "created_at": string;
    "id": string;
    "is_active": boolean;
    "name": string;
    "owner_id": string;
    "processing_policy": "local_only" | "hybrid" | "cloud_allowed";
    "slug": string;
  };

export type PaginatedResponse_ApiKeyResponse_ = {
    "items": Array<ApiKeyResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_UserDirectoryResponse_ = {
    "items": Array<UserDirectoryResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PaginatedResponse_WebhookEndpointResponse_ = {
    "items": Array<WebhookEndpointResponse>;
    "limit": number;
    "offset": number;
    "total": number;
  };

export type PasswordChangeRequest = {
    "current_password": string;
    "new_password": string;
  };

export type ProblemDetails = {
    "correlation_id"?: unknown;
    "detail": string;
    "errors"?: Array<Record<string, unknown>>;
    "instance"?: unknown;
    "status": number;
    "title": string;
    "type": string;
  };

export type ProfileResponse = {
    "avatar_url": string | null;
    "bio": string | null;
    "location": string | null;
    "user_id": string;
    "website": string | null;
  };

export type ProfileUpdate = {
    "bio"?: string | null;
    "location"?: string | null;
    "website"?: string | null;
  };

export type PromotionDecision = {
    "approved": boolean;
    "reasons"?: Array<string>;
  };

export type PromotionPolicy = {
    "expected_dataset_checksum"?: string | null;
    "expected_model_checksum"?: string | null;
    "max_false_accept_rate"?: number | null;
    "max_false_reject_rate"?: number | null;
    "min_anomaly_image_auroc"?: number | null;
    "min_anomaly_pixel_dice"?: number | null;
    "min_classification_accuracy"?: number | null;
    "min_detection_ap50"?: number | null;
    "min_detection_recall"?: number | null;
    "min_segmentation_iou"?: number | null;
    "min_tracking_mota"?: number | null;
    "require_held_out"?: boolean;
  };

export type ReadToolPolicy = {
    "data_class"?: string;
    "effect"?: string;
    "enabled"?: boolean;
    "owner_scope"?: string;
    "required_scopes"?: Array<string>;
    "timeout_seconds"?: number | null;
  };

export type RecipeCreate = {
    "description"?: string | null;
    "name": string;
  };

export type RecipeResponse = {
    "created_at": string;
    "created_by_id": string;
    "description": string | null;
    "id": string;
    "name": string;
    "status": string;
    "updated_at": string;
  };

export type RecipeUpdate = {
    "description"?: string | null;
    "name"?: string | null;
    "status"?: string | null;
  };

export type RecipeVersionCreate = {
    "evidence_retention"?: Record<string, unknown>;
    "model_version_id": string;
    "preprocessing"?: Record<string, unknown>;
    "regions_of_interest"?: Array<Record<string, unknown>>;
    "rules"?: Array<InspectionRuleSchema>;
    "stages"?: Array<AnomalyStage | SegmentationStage | MeasurementStage | OCRStage>;
    "timeout_settings"?: Record<string, unknown>;
    "version": string;
  };

export type RecipeVersionResponse = {
    "checksum": string;
    "checksum_version"?: number;
    "created_at": string;
    "created_by_id": string;
    "evidence_retention_json": Record<string, unknown>;
    "id": string;
    "model_version_id": string;
    "preprocessing_json": Record<string, unknown>;
    "published_at": string | null;
    "published_by_id": string | null;
    "recipe_id": string;
    "regions_of_interest_json": Array<Record<string, unknown>>;
    "rules_json": Array<Record<string, unknown>>;
    "stages_json"?: Array<Record<string, unknown>>;
    "status": string;
    "timeout_settings_json": Record<string, unknown>;
    "version": string;
  };

export type ResendVerificationRequest = {
    "email": string;
  };

export type ResetPasswordRequest = {
    "new_password": string;
    "token": string;
  };

export type RoboticsCalibrationProvenanceRead = {
    "approved_at": string;
    "calibration_checksum": string;
    "calibration_id": string;
    "camera_id": string;
    "snapshot_checksum": string;
    "station_id": string;
    "status": string;
  };

export type RoboticsCalibrationSnapshotRead = {
    "depth_sigma_m": number;
    "intrinsics": CameraIntrinsicsSnapshot;
    "pixel_sigma_px": number;
    "provenance": RoboticsCalibrationProvenanceRead;
    "world_T_camera": RoboticsTransform;
  };

export type RoboticsConfigurationCreate = {
    "calibration_version_id": string;
    "camera_id": string;
    "depth_sigma_m": number;
    "max_observation_age_seconds"?: number;
    "name": string;
    "pixel_sigma_px": number;
    "station_id": string;
    "world_T_camera": RoboticsTransform;
  };

export type RoboticsConfigurationRead = {
    "calibration_checksum": string;
    "calibration_snapshot": RoboticsCalibrationSnapshotRead;
    "calibration_snapshot_checksum": string;
    "calibration_version_id": string;
    "camera_id": string;
    "configuration_checksum": string;
    "created_at": string;
    "created_by_id": string;
    "depth_sigma_m": number;
    "id": string;
    "intrinsics": CameraIntrinsicsSnapshot;
    "max_observation_age_seconds": number;
    "name": string;
    "pixel_sigma_px": number;
    "station_id": string;
    "updated_at": string;
    "world_T_camera": RoboticsTransform;
  };

export type RoboticsJobCreate = {
    "bbox_xyxy_px"?: Array<unknown> | null;
    "benchmark_id"?: string | null;
    "configuration_id": string;
    "depth_encoding"?: "32FC1_m" | "16UC1_mm" | null;
    "depth_sha256"?: string | null;
    "image_height_px"?: number | null;
    "image_width_px"?: number | null;
    "keypoints"?: Array<RoboticsKeypoint>;
    "object_label"?: string | null;
    "observed_at"?: string | null;
    "rgb_sha256"?: string | null;
    "simulation_frame_id": string;
    "simulation_scene_id"?: string | null;
    "simulation_seed"?: number;
    "task": "object_localization" | "pose_benchmark" | "simulation_pick";
    "timeout_seconds"?: number;
  };

export type RoboticsJobRead = {
    "completed_at"?: string | null;
    "configuration_checksum": string;
    "configuration_id": string;
    "created_at": string;
    "created_by_id": string;
    "evidence"?: Array<RoboticsPickEvidence>;
    "id": string;
    "input": RoboticsJobCreate;
    "result_id"?: string | null;
    "status": "queued" | "claimed" | "observing" | "estimating_pose" | "planning" | "executing" | "verifying" | "cancel_requested" | "cancelled" | "succeeded" | "completed" | "failed";
  };

export type RoboticsJobResultSubmit = {
    "result": RoboticsLocalizationResult | RoboticsPoseBenchmarkResult | RoboticsSimulationPickResult;
  };

export type RoboticsJobTransition = {
    "evidence": RoboticsPickEvidence;
    "result"?: RoboticsSimulationPickResult | null;
    "status": "observing" | "estimating_pose" | "planning" | "executing" | "verifying" | "cancelled" | "succeeded" | "failed";
  };

export type RoboticsKeypoint = {
    "index": number;
    "u_px": number;
    "v_px": number;
  };

export type RoboticsLocalizationResult = {
    "calibration_checksum": string;
    "calibration_snapshot_checksum": string;
    "calibration_version_id": string;
    "camera_frame": string;
    "covariance_world_m2": Array<Array<number>>;
    "depth_sample_m": number;
    "object_label": string;
    "observed_at": string;
    "point_camera_m": Array<unknown>;
    "point_world_m": Array<unknown>;
    "result_type": string;
    "transform_direction": string;
    "translation_unit": string;
    "world_frame": string;
  };

export type RoboticsPickEvidence = {
    "calibration_snapshot_checksum"?: string | null;
    "controller_status"?: "succeeded" | "aborted" | "cancelled" | "rejected" | null;
    "duration_ms"?: number | null;
    "error_code"?: "occluded_target" | "stale_frame" | "pose_uncertain" | "out_of_workspace" | "unreachable" | "plan_failed" | "execution_failed" | "grasp_failed" | "timeout" | "cancelled" | "simulation_unavailable" | null;
    "execution_time_ms"?: number | null;
    "following_error_m"?: number | null;
    "frame_id"?: string | null;
    "grasp_verified"?: boolean | null;
    "gripper_closed"?: boolean | null;
    "object_attached"?: boolean | null;
    "observed_at"?: string | null;
    "occurred_at": string;
    "planner_id"?: string | null;
    "planning_time_ms"?: number | null;
    "pose_covariance_camera"?: Array<Array<number>> | null;
    "pose_world_object"?: RoboticsTransform | null;
    "reachable"?: boolean | null;
    "reprojection_rmse_px"?: number | null;
    "scene_id"?: string | null;
    "seed"?: number | null;
    "stage": "observing" | "estimating_pose" | "planning" | "executing" | "verifying" | "succeeded" | "failed" | "cancel_requested" | "cancelled";
    "summary": string;
    "target_label"?: string | null;
    "target_visible"?: boolean | null;
    "trajectory_checksum"?: string | null;
  };

export type RoboticsPoseBenchmarkResult = {
    "benchmark_id": string;
    "calibration_checksum": string;
    "calibration_snapshot_checksum": string;
    "calibration_version_id": string;
    "camera_T_object": RoboticsTransform;
    "covariance_order": string;
    "object_model_id": string;
    "observed_at": string;
    "pose_covariance_camera": Array<Array<number>>;
    "quaternion_order": string;
    "quaternion_xyzw": Array<unknown>;
    "reprojection_rmse_px": number;
    "result_type": string;
    "world_T_object": RoboticsTransform;
  };

export type RoboticsResultRead = {
    "created_at": string;
    "id": string;
    "job_id": string;
    "result": RoboticsLocalizationResult | RoboticsPoseBenchmarkResult | RoboticsSimulationPickResult;
  };

export type RoboticsSimulationPickResult = {
    "completed_at": string;
    "duration_ms": number;
    "evidence": Array<RoboticsPickEvidence>;
    "grasp_verified": boolean;
    "result_type": string;
    "scene_id": string;
    "seed": number;
    "stack_version": string;
    "started_at": string;
    "target_label": string;
  };

export type RoboticsTransform = {
    "child_frame": string;
    "matrix": Array<Array<number>>;
    "parent_frame": string;
    "translation_unit": string;
  };

export type RuleEvaluationContract = {
    "decision": InspectionDecision;
    "results"?: Array<RuleResultContract>;
  };

export type RuleResultContract = {
    "decision_on_fail"?: "FAIL" | "REVIEW";
    "details"?: Record<string, unknown>;
    "message"?: string;
    "passed": boolean;
    "rule_type": "object_presence" | "object_absence" | "object_count" | "confidence_threshold" | "max_defects" | "anomaly_threshold" | "mask_area_limit" | "dimension_tolerance" | "text_validation";
  };

export type RuntimeDetection = {
    "anomaly_score"?: number | null;
    "area_px"?: number | null;
    "bbox": Array<number>;
    "class_id": number;
    "class_name"?: string;
    "confidence": number;
    "heatmap"?: Array<Array<number>> | null;
    "label"?: string | null;
    "mask"?: Array<Array<number>> | null;
    "measurements"?: Record<string, number>;
    "text"?: string | null;
    "text_confidence"?: number | null;
    "track_id"?: string | null;
  };

export type RuntimeEngineCapability = {
    "available": boolean;
    "name": string;
    "reason"?: string | null;
    "version"?: string | null;
  };

export type RuntimeEventRequest = {
    "acquired_at": string;
    "event_id": string;
    "frame_number": number;
    "health": RuntimeHealthMetrics;
    "inspection_id"?: string | null;
    "model_version_id"?: string | null;
    "preview_base64"?: string | null;
    "recipe_version_id"?: string | null;
    "result": RuntimeEventResult;
  };

export type RuntimeEventResponse = {
    "inspection_id": string | null;
    "status": "accepted" | "duplicate";
  };

export type RuntimeEventResult = {
    "detections"?: Array<RuntimeDetection>;
    "end_to_end_latency_ms"?: number | null;
    "error_message"?: string | null;
    "image_height": number;
    "image_width": number;
    "inference_latency_ms"?: number | null;
    "latency"?: Record<string, unknown> | null;
    "lineage"?: InspectionLineageContract;
    "model_id": string;
    "model_version": string;
    "rule_evaluation"?: RuleEvaluationContract | null;
    "stage_results"?: Array<StageResultContract>;
    "tracking_events"?: Array<RuntimeTrackingEvent>;
    "tracking_session_id"?: string | null;
  };

export type RuntimeHealthMetrics = {
    "applied_deployment_generation"?: string | null;
    "continuous_queue_backlog"?: number;
    "continuous_queue_oldest_age_seconds"?: number;
    "delivery_failures"?: number;
    "desired_deployment_generation"?: string | null;
    "engine_capabilities"?: Record<string, RuntimeEngineCapability>;
    "fps": number;
    "frames_acquired": number;
    "frames_dropped": number;
    "frames_inferred": number;
    "last_error"?: string | null;
    "last_frame_at"?: string | null;
    "missed_triggers": number;
    "provider"?: string | null;
    "reconnects"?: number;
    "spool_backlog"?: number;
    "spool_bytes"?: number;
    "spool_oldest_age_seconds"?: number;
    "status": string;
    "trigger_queue_backlog"?: number;
    "trigger_queue_oldest_age_seconds"?: number;
    "trigger_timeouts": number;
  };

export type RuntimeHeartbeatRequest = {
    "metrics": RuntimeHealthMetrics;
    "status": string;
  };

export type RuntimeRecipeResponse = {
    "camera_id": string;
    "checksum": string;
    "deployment_generation"?: string | null;
    "deployment_id": string;
    "evidence_retention": Record<string, unknown>;
    "model_checksum"?: string | null;
    "model_id": string;
    "model_metadata"?: Record<string, unknown>;
    "model_version": string;
    "model_version_id": string;
    "preprocessing": Record<string, unknown>;
    "recipe_id": string;
    "recipe_version": string;
    "recipe_version_id": string;
    "regions_of_interest": Array<Record<string, unknown>>;
    "rules": Array<Record<string, unknown>>;
    "stages"?: Array<Record<string, unknown>>;
    "station_id": string;
    "timeout_settings": Record<string, unknown>;
    "tracking_zones"?: Array<Record<string, unknown>>;
  };

export type RuntimeRegisterRequest = {
    "camera_id"?: string | null;
    "name": string;
    "source_config"?: Record<string, unknown>;
    "source_type": CameraSourceType;
    "station_id": string;
  };

export type RuntimeRegisterResponse = {
    "camera_id": string;
    "token": string;
  };

export type RuntimeStartResponse = {
    "camera_id": string;
    "message": string;
    "status": string;
  };

export type RuntimeTrackingEvent = {
    "camera_id": string;
    "direction"?: "negative_to_positive" | "positive_to_negative" | null;
    "dwell_seconds"?: number | null;
    "event_id": string;
    "event_type": "line_crossing" | "zone_enter" | "zone_exit" | "dwell";
    "occurred_at": string;
    "session_id": string;
    "track_id": string;
    "x": number;
    "y": number;
    "zone_id": string;
    "zone_name"?: string;
  };

export type SegmentationMetrics = {
    "mean_dice": number;
    "mean_iou": number;
    "pixel_accuracy": number;
  };

export type SegmentationSignature = {
    "input_name": string;
    "input_shape": Array<unknown>;
    "mask_layout"?: "NCHW" | "NHWC";
    "mask_threshold"?: number;
    "mean"?: Array<unknown>;
    "output_name": string;
    "output_shape": Array<unknown>;
    "preprocessing"?: string;
    "std"?: Array<unknown>;
    "task"?: string | null;
  };

export type SegmentationStage = {
    "artifacts": Array<StageArtifactReference>;
    "provider": string;
    "signature": SegmentationSignature;
  };

export type ServerConfigurationView = {
    "auth"?: "bearer" | "none";
    "capabilities"?: Array<string>;
    "description"?: string;
    "display_name"?: string | null;
    "enabled"?: boolean;
    "endpoint": string;
    "name": string;
    "read_only_tools"?: Array<string>;
    "read_tool_policies"?: Record<string, ReadToolPolicy>;
    "revision": string | null;
    "setup_url"?: string | null;
    "source": "environment" | "database";
    "status"?: "available" | "disabled" | "invalid";
    "transport"?: string;
  };

export type ServerConfigurationWrite = {
    "auth"?: "bearer" | "none";
    "capabilities"?: Array<string>;
    "description"?: string;
    "display_name"?: string | null;
    "enabled"?: boolean;
    "endpoint": string;
    "expected_revision"?: string | null;
    "read_only_tools"?: Array<string>;
    "read_tool_policies"?: Record<string, ReadToolPolicy>;
    "setup_url"?: string | null;
    "transport"?: string;
  };

export type ServerDiscoveryRequest = {
    "auth"?: "none" | "bearer";
    "bearer_token"?: string | null;
    "endpoint": string;
  };

export type ServerRevisionRequest = {
    "expected_revision": string | null;
  };

export type ServerView = {
    "auth": string;
    "capabilities"?: Array<string>;
    "description"?: string;
    "display_name"?: string | null;
    "host": string;
    "name": string;
    "setup_url"?: string | null;
  };

export type SessionResponse = {
    "created_at": string;
    "expires_at": string;
    "id": string;
  };

export type SignInRequest = {
    "email": string;
    "mfa_code"?: string | null;
    "password": string;
  };

export type SignUpRequest = {
    "admin_invite_code"?: string | null;
    "email": string;
    "full_name"?: string | null;
    "password": string;
  };

export type StageArtifactReference = {
    "checksum": string;
    "key"?: string;
    "model_version"?: string | null;
    "model_version_id": string;
    "task"?: "anomaly" | "segmentation" | null;
  };

export type StageArtifactReferenceContract = {
    "checksum": string;
    "key"?: string | null;
    "model_version"?: string | null;
    "model_version_id": string;
    "status"?: string | null;
    "task"?: string | null;
    "test_only"?: boolean | null;
  };

export type StageCalibrationReferenceContract = {
    "calibration_checksum": string;
    "calibration_version_id": string;
    "camera_id"?: string | null;
    "lens_id"?: string | null;
    "station_id"?: string | null;
    "status"?: string | null;
    "version"?: string | null;
  };

export type StageResultContract = {
    "artifacts"?: Array<StageArtifactReferenceContract>;
    "calibration_checksum"?: string | null;
    "calibration_version_id"?: string | null;
    "calibrations"?: Array<StageCalibrationReferenceContract>;
    "detections"?: Array<RuntimeDetection>;
    "measurements"?: Array<MeasurementOutputContract>;
    "model_checksum"?: string | null;
    "model_version"?: string | null;
    "model_version_id"?: string | null;
    "ocr"?: Array<OCROutputContract>;
    "provider": "anomaly" | "segmentation" | "measurement" | "ocr";
    "transforms"?: Array<StageTransformContract>;
  };

export type StageTransformContract = {
    "kind"?: string;
    "reversible"?: boolean;
  };

export type StationCreate = {
    "config"?: Record<string, unknown>;
    "description"?: string | null;
    "location"?: string | null;
    "name": string;
    "status"?: string;
  };

export type StationResponse = {
    "config_json"?: Record<string, unknown>;
    "created_at": string;
    "created_by_id": string;
    "description": string | null;
    "id": string;
    "location": string | null;
    "name": string;
    "status": string;
    "updated_at": string;
  };

export type StationUpdate = {
    "config"?: Record<string, unknown> | null;
    "description"?: string | null;
    "location"?: string | null;
    "name"?: string | null;
    "status"?: string | null;
  };

export type StoredEvaluationResponse = {
    "promotion"?: PromotionDecision | null;
    "recorded_at": string;
    "report": EvaluationReport;
  };

export type ToolConsent = {
    "tool_ids": Array<string>;
    "version": number;
  };

export type ToolView = {
    "approved": boolean;
    "description": string;
    "eligible_reason"?: string | null;
    "executable"?: boolean;
    "fingerprint": string;
    "id": string;
    "input_schema": Record<string, unknown>;
    "name": string;
    "output_schema"?: Record<string, unknown> | null;
    "policy"?: ReadToolPolicy;
    "version"?: number;
  };

export type TrackingAnalyticsResponse = {
    "camera_id"?: string | null;
    "counts"?: Array<TrackingEventCount>;
    "recent_events"?: Array<TrackingEventItem>;
    "station_id"?: string | null;
    "total_events": number;
    "window_end": string;
    "window_start": string;
  };

export type TrackingEventCount = {
    "count": number;
    "event_type": "line_crossing" | "zone_enter" | "zone_exit" | "dwell";
    "zone_id": string;
    "zone_name": string;
  };

export type TrackingEventItem = {
    "camera_id": string;
    "direction": string | null;
    "dwell_seconds": number | null;
    "event_key": string;
    "event_type": "line_crossing" | "zone_enter" | "zone_exit" | "dwell";
    "id": string;
    "occurred_at": string;
    "session_id": string;
    "station_id": string;
    "track_id": string;
    "x": number;
    "y": number;
    "zone_id": string;
    "zone_name": string;
  };

export type TrackingMetrics = {
    "counting_error"?: number;
    "id_switches": number;
    "idf1"?: number | null;
    "mota": number;
  };

export type TrainingConfig = {
    "base_model"?: "yolo11n.pt" | "yolo11s.pt" | "yolo11m.pt" | "yolo11l.pt" | "yolo11x.pt" | "yolo26n.pt" | "yolo26s.pt" | "yolo26m.pt" | "yolo26l.pt" | "yolo26x.pt" | "crystal_conv_autoencoder" | "efficientad" | "patchcore" | string | string | null;
    "device"?: string | null;
    "quality_gates"?: TrainingQualityGates | null;
  };

export type TrainingInitMode = "base" | "finetune" | "resume";

export type TrainingJobCreate = {
    "base_model"?: "yolo11n.pt" | "yolo11s.pt" | "yolo11m.pt" | "yolo11l.pt" | "yolo11x.pt" | "yolo26n.pt" | "yolo26s.pt" | "yolo26m.pt" | "yolo26l.pt" | "yolo26x.pt" | "crystal_conv_autoencoder" | "efficientad" | "patchcore" | string | string;
    "batch_size"?: number;
    "config"?: TrainingConfig;
    "dataset_version_id": string;
    "device"?: string;
    "epochs"?: number;
    "freeze_layers"?: number | null;
    "idempotency_key"?: string | null;
    "image_size"?: number;
    "init_mode"?: TrainingInitMode;
    "learning_rate"?: number;
    "max_items"?: number;
    "model_id"?: string | null;
    "name": string;
    "provider"?: string;
    "quality_gates"?: TrainingQualityGates | null;
    "resume_job_id"?: string | null;
    "seed"?: number;
    "source_model_version_id"?: string | null;
    "timeout_seconds"?: number;
  };

export type TrainingJobResponse = {
    "cancel_requested": boolean;
    "completed_at": string | null;
    "config_json": Record<string, unknown>;
    "created_at": string;
    "created_by_id": string;
    "current_epoch": number;
    "dataset_checksum": string | null;
    "dataset_snapshot_json"?: Record<string, unknown>;
    "dataset_version_id": string;
    "dependency_versions_json"?: Record<string, unknown>;
    "error_message": string | null;
    "evaluation_json"?: Record<string, unknown>;
    "export_checksum": string | null;
    "export_storage_key": string | null;
    "id": string;
    "logs_json": Array<string>;
    "max_items"?: number;
    "metrics_json": Record<string, unknown>;
    "model_id": string | null;
    "model_version_id": string | null;
    "name": string;
    "portable_export_json": Record<string, unknown>;
    "progress": number;
    "provider": string;
    "seed"?: number;
    "started_at": string | null;
    "status": string;
    "timeout_seconds"?: number;
    "total_epochs": number;
  };

export type TrainingProviderCapabilityResponse = {
    "base_models"?: Array<string>;
    "devices"?: Array<string>;
    "enabled": boolean;
    "ready": boolean;
    "reason": string;
    "supported_tasks": Array<"object_detection" | "anomaly" | "classification" | "semantic_segmentation">;
  };

export type TrainingQualityGates = {
    "accuracy"?: number | null;
    "f1"?: number | null;
    "iou"?: number | null;
    "macro_f1"?: number | null;
    "map50"?: number | null;
    "map50_95"?: number | null;
    "precision"?: number | null;
    "recall"?: number | null;
  };

export type UserDirectoryResponse = {
    "email": string;
    "full_name": string | null;
    "id": string;
  };

export type UserProfileResponse = {
    "email": string;
    "full_name": string | null;
    "id": string;
    "is_verified": boolean;
    "mfa_enabled": boolean;
  };

export type UserProfileUpdate = {
    "full_name"?: string | null;
  };

export type ValidationError = {
    "ctx"?: Record<string, unknown>;
    "input"?: unknown;
    "loc": Array<string | number>;
    "msg": string;
    "type": string;
  };

export type VerifyEmailRequest = {
    "token": string;
  };

export type WebhookEndpointCreate = {
    "description"?: string | null;
    "events"?: Array<string>;
    "target_url": string;
  };

export type WebhookEndpointCreateResponse = {
    "created_at": string;
    "description": string | null;
    "events": Array<string>;
    "id": string;
    "is_active": boolean;
    "last_response_status": number | null;
    "last_tested_at": string | null;
    "signing_secret": string;
    "target_url": string;
    "updated_at": string;
  };

export type WebhookEndpointResponse = {
    "created_at": string;
    "description": string | null;
    "events": Array<string>;
    "id": string;
    "is_active": boolean;
    "last_response_status": number | null;
    "last_tested_at": string | null;
    "target_url": string;
    "updated_at": string;
  };

export type WebhookEndpointUpdate = {
    "description"?: string | null;
    "events"?: Array<string> | null;
    "is_active"?: boolean | null;
    "target_url"?: string | null;
  };

export type WebhookTestResponse = {
    "delivered": boolean;
    "error"?: string | null;
    "response_preview"?: string | null;
    "status_code"?: number | null;
  };

export type YieldBucket = {
    "bucket_end": string;
    "bucket_start": string;
    "error": number;
    "failed": number;
    "operational_yield"?: number | null;
    "operational_yield_pct"?: number | null;
    "passed": number;
    "pending": number;
    "review": number;
  };
