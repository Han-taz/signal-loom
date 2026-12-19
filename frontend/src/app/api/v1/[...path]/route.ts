import { forwardApiRequest } from "@/lib/api-proxy";

export const dynamic = "force-dynamic";

interface RouteContext {
  params: Promise<{ path: string[] }>;
}

export async function GET(
  request: Request,
  context: RouteContext,
): Promise<Response> {
  const { path } = await context.params;
  return forwardApiRequest(request, path);
}

export async function POST(
  request: Request,
  context: RouteContext,
): Promise<Response> {
  const { path } = await context.params;
  return forwardApiRequest(request, path);
}

export async function PUT(
  request: Request,
  context: RouteContext,
): Promise<Response> {
  const { path } = await context.params;
  return forwardApiRequest(request, path);
}

export async function PATCH(
  request: Request,
  context: RouteContext,
): Promise<Response> {
  const { path } = await context.params;
  return forwardApiRequest(request, path);
}

export async function DELETE(
  request: Request,
  context: RouteContext,
): Promise<Response> {
  const { path } = await context.params;
  return forwardApiRequest(request, path);
}
