"use client";

import { AlertTriangle, RefreshCw } from "lucide-react";
import { Component, type ErrorInfo, type ReactNode } from "react";

interface ErrorBoundaryProps {
  children: ReactNode;
  title?: string;
  description?: string;
  retryLabel?: string;
  resetKey?: string;
}

interface ErrorBoundaryState {
  hasError: boolean;
  errorMessage: string;
}

/**
 * Local React Error Boundary isolating render crashes below Workspace's Kill Switch bar
 * so emergency trading controls remain mounted and interactive during UI faults.
 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  override state: ErrorBoundaryState = {
    hasError: false,
    errorMessage: "",
  };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error?.message || "Unexpected rendering error",
    };
  }

  override componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Error is surfaced in the local fallback card without unmounting parent safety controls.
  }

  override componentDidUpdate(prevProps: ErrorBoundaryProps): void {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false, errorMessage: "" });
    }
  }

  private handleReset = () => {
    this.setState({ hasError: false, errorMessage: "" });
  };

  override render(): ReactNode {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <div
        role="alert"
        data-testid="panel-error-boundary"
        className="flex flex-col items-start gap-3 rounded-xl border border-danger-border bg-surface p-6 text-foreground shadow-sm"
      >
        <div className="flex items-center gap-2 text-danger-text">
          <AlertTriangle size={18} aria-hidden="true" />
          <h2 className="text-sm font-semibold">
            {this.props.title ?? "화면 일부를 불러오는 중 오류가 발생했습니다"}
          </h2>
        </div>
        <p className="text-xs leading-relaxed text-muted-foreground">
          {this.props.description ??
            "상단 킬 스위치와 안전 제어는 계속 정상 동작합니다. 아래 버튼으로 이 영역만 다시 불러오거나 페이지를 새로고침해 주세요."}
        </p>
        {this.state.errorMessage && (
          <code className="max-w-full overflow-x-auto rounded-md border border-border bg-canvas px-2.5 py-1.5 font-mono text-xs text-muted-foreground">
            {this.state.errorMessage}
          </code>
        )}
        <button
          type="button"
          data-testid="error-boundary-retry-btn"
          onClick={this.handleReset}
          className="inline-flex items-center gap-1.5 rounded-lg border border-border-strong bg-surface-elevated px-3 py-1.5 text-xs font-medium text-foreground transition-colors hover:border-accent"
        >
          <RefreshCw size={13} aria-hidden="true" />
          <span>{this.props.retryLabel ?? "다시 시도"}</span>
        </button>
      </div>
    );
  }
}
