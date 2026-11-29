import express from "express";

export interface HealthStatus {
  service: string;
  healthy: boolean;
}

export type ServiceId = string;

export function buildHealthPayload(service: ServiceId): HealthStatus {
  return { service, healthy: true };
}

export function registerRoutes(app: any): void {
  // TODO: add request rate limiting middleware
  app.get("/health", (_req: any, res: any) => {
    res.json(buildHealthPayload("web"));
  });
}
