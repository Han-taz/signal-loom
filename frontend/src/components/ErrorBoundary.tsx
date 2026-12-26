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
 * Contains a render crash to one region of the frame, so the halt button and the other regions
 * keep working.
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
        className="flex flex-col items-start gap-3 bg-surface p-4 text-foreground"
      >
        <div className="flex items-center gap-2 text-danger-text">
          <AlertTriangle size={18} aria-hidden="true" />
          <h2 className="text-sm font-semibold">
            {this.props.title ?? "이 영역을 표시하지 못했습니다"}
          </h2>
        </div>
        <p className="text-xs leading-relaxed text-muted-foreground">
          {this.props.description ??
            "전체 정지와 다른 영역은 계속 동작합니다. 이 영역만 다시 불러올 수 있습니다."}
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
          className="inline-flex h-7 items-center gap-1.5 rounded-md border border-border-strong bg-surface px-2.5 text-xs font-medium text-foreground transition-colors hover:border-accent"
        >
          <RefreshCw size={13} aria-hidden="true" />
          <span>{this.props.retryLabel ?? "다시 시도"}</span>
        </button>
      </div>
    );
  }
}
