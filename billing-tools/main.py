from __future__ import annotations

import hmac
import os
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import uuid4

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader
from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, Field


def timestamp() -> str:
    return datetime.now(UTC).isoformat()


class InvoiceRecord(BaseModel):
    invoice_id: str
    customer_id: str
    amount: float
    currency: str = "USD"
    due_date: str | None = None
    description: str = ""
    status: Literal["open", "paid", "canceled"] = "open"
    created_at: str = Field(default_factory=timestamp)
    canceled_at: str | None = None


class BillingEvent(BaseModel):
    event_type: str
    message: str
    occurred_at: str = Field(default_factory=timestamp)
    metadata: dict[str, str | float] = Field(default_factory=dict)


class CreateInvoiceRequest(BaseModel):
    customer_id: str = Field(min_length=1)
    amount: float = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3, default="USD")
    due_date: str | None = None
    description: str = ""


class CancelInvoiceRequest(BaseModel):
    reason: str = Field(default="Canceled by request", min_length=1, max_length=500)


class UpdateBillingAddressRequest(BaseModel):
    billing_address: str = Field(min_length=1, max_length=1_000)


class ApplyPaymentRequest(BaseModel):
    amount: float = Field(gt=0)
    payment_reference: str = Field(min_length=1, max_length=200)


class GenerateStatementRequest(BaseModel):
    period_start: str | None = None
    period_end: str | None = None


class UpdatePaymentMethodRequest(BaseModel):
    payment_method_token: str = Field(min_length=4, max_length=500)
    payment_method_type: str = Field(default="card", min_length=1, max_length=50)


class InvoiceListResponse(BaseModel):
    customer_id: str
    invoice_count: int
    invoices: list[InvoiceRecord]


class PendingCustomerInvoices(BaseModel):
    customer_id: str
    pending_invoice_count: int
    outstanding_totals: dict[str, float]
    invoices: list[InvoiceRecord]


class PendingCustomersResponse(BaseModel):
    customer_count: int
    customers: list[PendingCustomerInvoices]
    retrieved_at: str = Field(default_factory=timestamp)


class BalanceResponse(BaseModel):
    customer_id: str
    balance: float
    currency: str = "USD"
    retrieved_at: str = Field(default_factory=timestamp)


class PaymentMethodUpdateResponse(BaseModel):
    customer_id: str
    payment_method_type: str
    payment_method_last_four: str
    updated_at: str


class BillingHistoryResponse(BaseModel):
    customer_id: str
    event_count: int
    events: list[BillingEvent]


class StatementResponse(BaseModel):
    customer_id: str
    period_start: str | None
    period_end: str | None
    balance: float
    invoices: list[InvoiceRecord]
    activity: list[BillingEvent]
    generated_at: str = Field(default_factory=timestamp)


class BillingStore:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.invoices: dict[str, InvoiceRecord] = {}
        self.customer_invoices: dict[str, list[str]] = {}
        self.account_balances: dict[str, float] = {}
        self.billing_addresses: dict[str, str] = {}
        self.payment_methods: dict[str, dict[str, str]] = {}
        self.billing_history: dict[str, list[BillingEvent]] = {}
        self._seed()

    def _seed(self) -> None:
        samples = [
            InvoiceRecord(
                invoice_id="inv_001",
                customer_id="cust_acme",
                amount=1500.00,
                currency="USD",
                due_date="2026-07-15",
                description="Cloud hosting - June 2026",
                status="open",
            ),
            InvoiceRecord(
                invoice_id="inv_002",
                customer_id="cust_acme",
                amount=320.50,
                currency="USD",
                due_date="2026-06-30",
                description="API usage overage - May 2026",
                status="paid",
            ),
            InvoiceRecord(
                invoice_id="inv_003",
                customer_id="cust_globex",
                amount=8750.00,
                currency="EUR",
                due_date="2026-07-01",
                description="Enterprise license Q3 2026",
                status="open",
            ),
            InvoiceRecord(
                invoice_id="inv_004",
                customer_id="cust_globex",
                amount=450.00,
                currency="EUR",
                due_date="2026-05-15",
                description="Support add-on - April 2026",
                status="paid",
            ),
            InvoiceRecord(
                invoice_id="inv_005",
                customer_id="cust_wayne",
                amount=12000.00,
                currency="USD",
                due_date="2026-08-01",
                description="Annual platform subscription",
                status="open",
            ),
        ]
        for invoice in samples:
            self.invoices[invoice.invoice_id] = invoice
            self.customer_invoices.setdefault(invoice.customer_id, []).append(invoice.invoice_id)
        self.account_balances.update(
            {
                "cust_acme": 1500.00,
                "cust_globex": 8750.00,
                "cust_wayne": 12000.00,
            }
        )
        self.billing_addresses.update(
            {
                "cust_acme": "742 Evergreen Terrace, Springfield, IL 62704",
                "cust_globex": "100 Industrial Way, Shelbyville, IL 62565",
                "cust_wayne": "1007 Mountain Drive, Gotham, NJ 07001",
            }
        )
        self.payment_methods.update(
            {
                "cust_acme": {
                    "payment_method_type": "card",
                    "payment_method_token": "demo_visa_4242",
                    "updated_at": "2026-01-10T09:00:00+00:00",
                },
                "cust_globex": {
                    "payment_method_type": "sepa",
                    "payment_method_token": "demo_sepa_de89",
                    "updated_at": "2026-02-20T14:30:00+00:00",
                },
                "cust_wayne": {
                    "payment_method_type": "card",
                    "payment_method_token": "demo_amex_1234",
                    "updated_at": "2026-03-05T11:00:00+00:00",
                },
            }
        )

    def append_history(
        self,
        customer_id: str,
        event_type: str,
        message: str,
        **metadata: str | float,
    ) -> None:
        self.billing_history.setdefault(customer_id, []).append(
            BillingEvent(event_type=event_type, message=message, metadata=metadata)
        )


STORE = BillingStore()
TOOL_API_KEY_HEADER = APIKeyHeader(name="X-Tool-Key", auto_error=False)
mcp_server = MCPServer(
    "billing-tools",
    description="Synthetic read and approved-write Billing operations.",
)
mcp_http_app = mcp_server.streamable_http_app(
    streamable_http_path="/mcp",
    stateless_http=True,
    json_response=True,
    host="0.0.0.0",
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp_http_app.router.lifespan_context(mcp_http_app):
        yield


async def require_tool_api_key(
    api_key: Annotated[str | None, Depends(TOOL_API_KEY_HEADER)],
) -> None:
    expected = os.environ.get("TOOL_API_KEY", "")
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="TOOL_API_KEY is not configured.",
        )
    if not api_key or not hmac.compare_digest(api_key, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Tool-Key.",
        )


app = FastAPI(
    title="Billing Tools REST Service",
    version="2.0.0",
    description="Synthetic billing operations exposed to Foundry through an OpenAPI toolbox.",
    docs_url=None,
    redoc_url=None,
    lifespan=lifespan,
)
protected = APIRouter(dependencies=[Depends(require_tool_api_key)])


@app.get("/health", tags=["Health"], operation_id="healthCheck")
async def health() -> dict[str, str]:
    return {"status": "ok", "service": "billing-tools"}


@protected.post(
    "/invoices",
    response_model=InvoiceRecord,
    status_code=status.HTTP_201_CREATED,
    tags=["Invoices"],
    operation_id="createInvoice",
)
async def create_invoice(request: CreateInvoiceRequest) -> InvoiceRecord:
    with STORE.lock:
        invoice = InvoiceRecord(
            invoice_id=f"inv_{uuid4().hex[:10]}",
            **request.model_dump(),
        )
        STORE.invoices[invoice.invoice_id] = invoice
        STORE.customer_invoices.setdefault(invoice.customer_id, []).append(invoice.invoice_id)
        STORE.account_balances[invoice.customer_id] = round(
            STORE.account_balances.get(invoice.customer_id, 0.0) + invoice.amount,
            2,
        )
        STORE.append_history(
            invoice.customer_id,
            "invoice_created",
            f"Invoice {invoice.invoice_id} created.",
            invoice_id=invoice.invoice_id,
            amount=invoice.amount,
        )
        return invoice.model_copy()


@protected.get(
    "/invoices/{invoice_id}",
    response_model=InvoiceRecord,
    tags=["Invoices"],
    operation_id="getInvoice",
)
async def get_invoice(invoice_id: str) -> InvoiceRecord:
    with STORE.lock:
        invoice = STORE.invoices.get(invoice_id)
        if not invoice:
            raise HTTPException(status_code=404, detail=f"Invoice {invoice_id} not found.")
        return invoice.model_copy()


@protected.get(
    "/customers/{customer_id}/invoices",
    response_model=InvoiceListResponse,
    tags=["Invoices"],
    operation_id="listInvoices",
)
async def list_invoices(
    customer_id: str,
    invoice_status: str | None = Query(default=None, alias="status"),
) -> InvoiceListResponse:
    with STORE.lock:
        invoices = [
            STORE.invoices[invoice_id].model_copy()
            for invoice_id in STORE.customer_invoices.get(customer_id, [])
        ]
        if invoice_status:
            invoices = [invoice for invoice in invoices if invoice.status == invoice_status]
        return InvoiceListResponse(
            customer_id=customer_id,
            invoice_count=len(invoices),
            invoices=invoices,
        )


@protected.get(
    "/customers/pending-invoices",
    response_model=PendingCustomersResponse,
    tags=["Customers"],
    operation_id="listCustomersWithPendingInvoices",
)
async def list_customers_with_pending_invoices() -> PendingCustomersResponse:
    with STORE.lock:
        pending_by_customer: dict[str, list[InvoiceRecord]] = {}
        for invoice in STORE.invoices.values():
            if invoice.status != "open":
                continue
            pending_by_customer.setdefault(invoice.customer_id, []).append(
                invoice.model_copy()
            )

        customers = []
        for customer_id, invoices in sorted(pending_by_customer.items()):
            totals: dict[str, float] = {}
            for invoice in invoices:
                totals[invoice.currency] = round(
                    totals.get(invoice.currency, 0.0) + invoice.amount,
                    2,
                )
            customers.append(
                PendingCustomerInvoices(
                    customer_id=customer_id,
                    pending_invoice_count=len(invoices),
                    outstanding_totals=totals,
                    invoices=sorted(
                        invoices,
                        key=lambda invoice: (
                            invoice.due_date or "",
                            invoice.invoice_id,
                        ),
                    ),
                )
            )
        return PendingCustomersResponse(
            customer_count=len(customers),
            customers=customers,
        )


@protected.post(
    "/invoices/{invoice_id}/cancel",
    response_model=InvoiceRecord,
    tags=["Invoices"],
    operation_id="cancelInvoice",
)
async def cancel_invoice(invoice_id: str, request: CancelInvoiceRequest) -> InvoiceRecord:
    with STORE.lock:
        invoice = STORE.invoices.get(invoice_id)
        if not invoice:
            raise HTTPException(status_code=404, detail=f"Invoice {invoice_id} not found.")
        if invoice.status != "open":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Invoice {invoice_id} is already {invoice.status}.",
            )
        invoice.status = "canceled"
        invoice.canceled_at = timestamp()
        STORE.account_balances[invoice.customer_id] = round(
            STORE.account_balances.get(invoice.customer_id, 0.0) - invoice.amount,
            2,
        )
        STORE.append_history(
            invoice.customer_id,
            "invoice_canceled",
            f"Invoice {invoice_id} canceled.",
            invoice_id=invoice_id,
            reason=request.reason,
        )
        return invoice.model_copy()


@protected.put(
    "/customers/{customer_id}/billing-address",
    tags=["Customers"],
    operation_id="updateBillingAddress",
)
async def update_billing_address(
    customer_id: str,
    request: UpdateBillingAddressRequest,
) -> dict[str, str]:
    with STORE.lock:
        STORE.billing_addresses[customer_id] = request.billing_address
        STORE.append_history(
            customer_id,
            "billing_address_updated",
            "Billing address updated.",
        )
        return {
            "customer_id": customer_id,
            "billing_address": request.billing_address,
            "updated_at": timestamp(),
        }


@protected.get(
    "/customers/{customer_id}/balance",
    response_model=BalanceResponse,
    tags=["Customers"],
    operation_id="getAccountBalance",
)
async def get_account_balance(customer_id: str) -> BalanceResponse:
    with STORE.lock:
        return BalanceResponse(
            customer_id=customer_id,
            balance=round(STORE.account_balances.get(customer_id, 0.0), 2),
        )


@protected.post(
    "/customers/{customer_id}/payments",
    tags=["Payments"],
    operation_id="applyPayment",
)
async def apply_payment(customer_id: str, request: ApplyPaymentRequest) -> dict[str, str | float]:
    with STORE.lock:
        balance = round(
            STORE.account_balances.get(customer_id, 0.0) - request.amount,
            2,
        )
        STORE.account_balances[customer_id] = balance
        STORE.append_history(
            customer_id,
            "payment_applied",
            f"Payment {request.payment_reference} applied.",
            amount=request.amount,
            payment_reference=request.payment_reference,
        )
        return {
            "customer_id": customer_id,
            "amount_applied": request.amount,
            "payment_reference": request.payment_reference,
            "remaining_balance": balance,
            "processed_at": timestamp(),
        }


@protected.post(
    "/customers/{customer_id}/statement",
    response_model=StatementResponse,
    tags=["Statements"],
    operation_id="generateStatement",
)
async def generate_statement(
    customer_id: str,
    request: GenerateStatementRequest | None = None,
) -> StatementResponse:
    request = request or GenerateStatementRequest()
    with STORE.lock:
        invoices = [
            STORE.invoices[invoice_id].model_copy()
            for invoice_id in STORE.customer_invoices.get(customer_id, [])
        ]
        activity = [event.model_copy() for event in STORE.billing_history.get(customer_id, [])]
        return StatementResponse(
            customer_id=customer_id,
            period_start=request.period_start,
            period_end=request.period_end,
            balance=round(STORE.account_balances.get(customer_id, 0.0), 2),
            invoices=invoices,
            activity=activity,
        )


@protected.put(
    "/customers/{customer_id}/payment-method",
    response_model=PaymentMethodUpdateResponse,
    tags=["Payments"],
    operation_id="updatePaymentMethod",
)
async def update_payment_method(
    customer_id: str,
    request: UpdatePaymentMethodRequest,
) -> PaymentMethodUpdateResponse:
    with STORE.lock:
        updated_at = timestamp()
        STORE.payment_methods[customer_id] = {
            "payment_method_type": request.payment_method_type,
            "payment_method_token": request.payment_method_token,
            "updated_at": updated_at,
        }
        STORE.append_history(
            customer_id,
            "payment_method_updated",
            "Payment method updated.",
            payment_method_type=request.payment_method_type,
        )
        return PaymentMethodUpdateResponse(
            customer_id=customer_id,
            payment_method_type=request.payment_method_type,
            payment_method_last_four=request.payment_method_token[-4:],
            updated_at=updated_at,
        )


@protected.get(
    "/customers/{customer_id}/billing-history",
    response_model=BillingHistoryResponse,
    tags=["History"],
    operation_id="getBillingHistory",
)
async def get_billing_history(
    customer_id: str,
    limit: int = 20,
) -> BillingHistoryResponse:
    bounded_limit = max(1, min(limit, 100))
    with STORE.lock:
        events = [
            event.model_copy()
            for event in STORE.billing_history.get(customer_id, [])[-bounded_limit:]
        ]
        return BillingHistoryResponse(
            customer_id=customer_id,
            event_count=len(events),
            events=events,
        )


@mcp_server.tool(
    name="getInvoice",
    description="Get a synthetic invoice by invoice ID.",
)
async def get_invoice_tool(invoice_id: str) -> dict[str, object]:
    return (await get_invoice(invoice_id)).model_dump(mode="json")


@mcp_server.tool(
    name="listInvoices",
    description="List synthetic invoices for a customer.",
)
async def list_invoices_tool(
    customer_id: str,
    status: str | None = None,
) -> dict[str, object]:
    return (await list_invoices(customer_id, status)).model_dump(mode="json")


@mcp_server.tool(
    name="listCustomersWithPendingInvoices",
    description=(
        "List every customer with at least one open invoice, including pending "
        "invoice IDs, due dates, and totals by currency."
    ),
)
async def list_customers_with_pending_invoices_tool() -> dict[str, object]:
    return (await list_customers_with_pending_invoices()).model_dump(mode="json")


@mcp_server.tool(
    name="getAccountBalance",
    description="Read a synthetic customer balance.",
)
async def get_account_balance_tool(customer_id: str) -> dict[str, object]:
    return (await get_account_balance(customer_id)).model_dump(mode="json")


@mcp_server.tool(
    name="getBillingHistory",
    description="Read recent synthetic billing history.",
)
async def get_billing_history_tool(
    customer_id: str,
    limit: int = 20,
) -> dict[str, object]:
    return (await get_billing_history(customer_id, limit)).model_dump(mode="json")


@mcp_server.tool(
    name="createInvoice",
    description="Create a synthetic invoice. This sensitive write requires approval.",
)
async def create_invoice_tool(
    customer_id: str,
    amount: float,
    currency: str = "USD",
    due_date: str | None = None,
    description: str = "",
) -> dict[str, object]:
    return (
        await create_invoice(
            CreateInvoiceRequest(
                customer_id=customer_id,
                amount=amount,
                currency=currency,
                due_date=due_date,
                description=description,
            )
        )
    ).model_dump(mode="json")


@mcp_server.tool(
    name="cancelInvoice",
    description="Cancel an open synthetic invoice. This sensitive write requires approval.",
)
async def cancel_invoice_tool(
    invoice_id: str,
    reason: str = "Canceled by request",
) -> dict[str, object]:
    return (
        await cancel_invoice(
            invoice_id,
            CancelInvoiceRequest(reason=reason),
        )
    ).model_dump(mode="json")


@mcp_server.tool(
    name="updateBillingAddress",
    description="Update a synthetic billing address. This sensitive write requires approval.",
)
async def update_billing_address_tool(
    customer_id: str,
    billing_address: str,
) -> dict[str, str]:
    return await update_billing_address(
        customer_id,
        UpdateBillingAddressRequest(billing_address=billing_address),
    )


@mcp_server.tool(
    name="applyPayment",
    description="Apply a synthetic payment. This sensitive write requires approval.",
)
async def apply_payment_tool(
    customer_id: str,
    amount: float,
    payment_reference: str,
) -> dict[str, str | float]:
    return await apply_payment(
        customer_id,
        ApplyPaymentRequest(
            amount=amount,
            payment_reference=payment_reference,
        ),
    )


@mcp_server.tool(
    name="generateStatement",
    description="Generate a synthetic billing statement.",
)
async def generate_statement_tool(
    customer_id: str,
    period_start: str | None = None,
    period_end: str | None = None,
) -> dict[str, object]:
    return (
        await generate_statement(
            customer_id,
            GenerateStatementRequest(
                period_start=period_start,
                period_end=period_end,
            ),
        )
    ).model_dump(mode="json")


@mcp_server.tool(
    name="updatePaymentMethod",
    description="Replace a synthetic payment method. This sensitive write requires approval.",
)
async def update_payment_method_tool(
    customer_id: str,
    payment_method_token: str,
    payment_method_type: str = "card",
) -> dict[str, object]:
    return (
        await update_payment_method(
            customer_id,
            UpdatePaymentMethodRequest(
                payment_method_token=payment_method_token,
                payment_method_type=payment_method_type,
            ),
        )
    ).model_dump(mode="json")


app.include_router(protected)


@app.middleware("http")
async def add_correlation_id(request: Request, call_next):
    correlation_id = request.headers.get("X-Correlation-ID") or uuid4().hex
    if request.url.path == "/mcp":
        expected = os.environ.get("TOOL_API_KEY", "")
        provided = request.headers.get("X-Tool-Key")
        if not expected:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"detail": "TOOL_API_KEY is not configured."},
                headers={"X-Correlation-ID": correlation_id},
            )
        if not provided or not hmac.compare_digest(provided, expected):
            return JSONResponse(
                status_code=status.HTTP_401_UNAUTHORIZED,
                content={"detail": "Invalid or missing X-Tool-Key."},
                headers={"X-Correlation-ID": correlation_id},
            )
    response: Response = await call_next(request)
    response.headers["X-Correlation-ID"] = correlation_id
    return response


app.mount("/", mcp_http_app)


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8091")),
    )
