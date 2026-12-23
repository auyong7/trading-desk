export interface SubmitResult {
  status: string;
  order?: { broker_order_id: string; symbol: string; qty: number; status: string };
  risk?: { checks: { name: string; checked?: boolean }[] } | null;
}
