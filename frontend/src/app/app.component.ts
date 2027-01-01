import { Component, OnInit, ViewChild, ElementRef, AfterViewChecked } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { forkJoin, of, Subscription } from 'rxjs';
import { catchError, map } from 'rxjs/operators';

interface ChatMessage {
  role: string;
  content: string;
  sources?: string[];
  tools?: string[];
  gitComparison?: any;
  metadata?: any;
}

interface SessionDocument {
  id: string;
  filename: string;
  created_at?: string;
}

interface ChatSession {
  id: string;
  title: string;
  messages?: ChatMessage[];
  documents?: SessionDocument[];
  pull_request_workflows?: any[];
}

interface ActiveChatRequest {
  requestId: string;
  sessionId: string;
  model: string;
  prompt: string;
  userMessage: ChatMessage;
  originalTitle: string;
  stopRequested: boolean;
  restorePromptOnStop: boolean;
}

@Component({
  selector: 'app-root',
  templateUrl: './app.component.html'
})
export class AppComponent implements OnInit, AfterViewChecked {
  @ViewChild('messagesContainer') private messagesContainer?: ElementRef;
  @ViewChild('fileInput') private fileInput?: ElementRef<HTMLInputElement>;

  api = 'http://127.0.0.1:8000';
  models: string[] = [];
  selectedModel = '';
  modelsLoading = false;
  modelsError = '';
  sessions: ChatSession[] = [];
  activeSession: ChatSession | null = null;
  messages: ChatMessage[] = [];
  documents: SessionDocument[] = [];
  pullRequestWorkflows: any[] = [];
  input = '';
  busy = false;
  busyMessage = 'Thinking...';
  uploading = false;
  uploadingFileName = '';
  deletingDocIds = new Set<string>();
  status = '';
  pullRequestBusy = false;
  confirmPullRequest = false;
  darkTheme = true;
  settingsOpen = false;
  clearingChats = false;
  themeSaving = false;
  settingsError = '';
  private themeRequestSequence = 0;
  private shouldScroll = false;
  private selectionSaveTimer: ReturnType<typeof setTimeout> | null = null;
  private selectionSaveSequence = 0;
  private activeChatRequest: ActiveChatRequest | null = null;
  private chatSubscription: Subscription | null = null;
  stoppingChat = false;

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
    this.applyTheme();
    this.loadThemePreference();
    this.loadModels();
    this.loadSessions();
  }

  ngAfterViewChecked(): void {
    if (this.shouldScroll) {
      this.scrollToBottom();
      this.shouldScroll = false;
    }
  }

  private scrollToBottom(): void {
    try {
      if (this.messagesContainer) {
        const el = this.messagesContainer.nativeElement;
        el.scrollTop = el.scrollHeight;
      }
    } catch {}
  }

  private loadModels(): void {
    this.modelsLoading = true;
    this.modelsError = '';
    this.http.get<{ models: string[]; default_model: string }>(`${this.api}/api/models`).subscribe({
      next: result => {
        this.models = result.models;
        this.selectedModel = this.models.includes(result.default_model)
          ? result.default_model
          : this.models[0] || '';
        this.modelsLoading = false;
        if (!this.models.length) this.modelsError = 'No Ollama models are installed.';
      },
      error: () => {
        this.modelsLoading = false;
        this.modelsError = 'Could not load models from Ollama.';
      }
    });
  }

  loadSessions(): void {
    this.http.get<ChatSession[]>(`${this.api}/api/sessions`).subscribe({
      next: rows => (this.sessions = rows),
      error: () => (this.status = 'Cannot reach FastAPI backend. Make sure it is running.')
    });
  }

  newChat(): void {
    if (this.clearingChats) return;
    this.stopGeneration(false);
    this.resetPullRequestUi();
    this.http.post<ChatSession>(`${this.api}/api/sessions`, {}).subscribe({
      next: s => {
        this.activeSession = s;
        this.messages = [];
        this.documents = s.documents || [];
        this.pullRequestWorkflows = [];
        this.status = '';
        this.loadSessions();
      },
      error: () => (this.status = 'Failed to create a new chat session.')
    });
  }

  openChat(s: ChatSession): void {
    if (this.clearingChats) return;
    this.stopGeneration(false);
    this.resetPullRequestUi();
    this.http.get<ChatSession>(`${this.api}/api/sessions/${s.id}`).subscribe({
      next: full => {
        this.activeSession = full;
        this.messages = (full.messages || []).map((message: any) => ({
          ...message,
          gitComparison: message.metadata?.git_comparison || undefined
        }));
        this.documents = full.documents || [];
        this.pullRequestWorkflows = full.pull_request_workflows || [];
        this.confirmPullRequest = false;
        this.status = '';
        this.shouldScroll = true;
      },
      error: () => (this.status = 'Failed to load chat session.')
    });
  }

  deleteChat(s: ChatSession, event: Event): void {
    event.stopPropagation();
    if (this.clearingChats) return;
    if (this.activeSession?.id === s.id) this.stopGeneration(false);
    this.http.delete(`${this.api}/api/sessions/${s.id}`).subscribe({
      next: () => {
        if (this.activeSession?.id === s.id) {
          this.resetPullRequestUi();
          this.activeSession = null;
          this.messages = [];
          this.documents = [];
          this.pullRequestWorkflows = [];
          this.status = '';
        }
        this.loadSessions();
      },
      error: () => (this.status = 'Failed to delete chat session.')
    });
  }

  clearAllChats(): void {
    const sessions = [...this.sessions];
    if (this.busy || this.clearingChats || !sessions.length ||
        !window.confirm(`Delete all ${sessions.length} chats and their uploaded documents? This cannot be undone.`)) {
      return;
    }

    this.clearingChats = true;
    forkJoin(sessions.map(session =>
      this.http.delete(`${this.api}/api/sessions/${session.id}`).pipe(
        map(() => true),
        catchError(() => of(false))
      )
    )).subscribe({
      next: deleted => {
        const deletedIds = new Set(sessions
          .filter((_, index) => deleted[index])
          .map(session => session.id));
        this.sessions = this.sessions.filter(session => !deletedIds.has(session.id));
        if (this.activeSession && deletedIds.has(this.activeSession.id)) {
          this.resetPullRequestUi();
          this.activeSession = null;
          this.messages = [];
          this.documents = [];
          this.pullRequestWorkflows = [];
        }
        const failedCount = deleted.filter(success => !success).length;
        this.status = failedCount
          ? `Could not delete ${failedCount} of ${sessions.length} chats.`
          : '';
        this.clearingChats = false;
        if (failedCount) window.alert(this.status);
        this.loadSessions();
      }
    });
  }

  private loadThemePreference(): void {
    const sequence = this.themeRequestSequence;
    this.http.get<{ dark_theme: boolean }>(`${this.api}/api/settings/theme`).subscribe({
      next: preference => {
        if (sequence !== this.themeRequestSequence) return;
        this.darkTheme = preference.dark_theme;
        this.settingsError = '';
        this.applyTheme();
      },
      error: () => {
        if (sequence === this.themeRequestSequence) {
          this.settingsError = 'Could not load the saved theme. Using dark theme.';
        }
      }
    });
  }

  setDarkTheme(event: Event): void {
    const previousTheme = this.darkTheme;
    this.darkTheme = (event.target as HTMLInputElement).checked;
    const sequence = ++this.themeRequestSequence;
    this.themeSaving = true;
    this.settingsError = '';
    this.applyTheme();
    this.http.put<{ dark_theme: boolean }>(
      `${this.api}/api/settings/theme`,
      { dark_theme: this.darkTheme }
    ).subscribe({
      next: preference => {
        if (sequence !== this.themeRequestSequence) return;
        this.darkTheme = preference.dark_theme;
        this.themeSaving = false;
        this.applyTheme();
      },
      error: () => {
        if (sequence !== this.themeRequestSequence) return;
        this.darkTheme = previousTheme;
        this.themeSaving = false;
        this.settingsError = 'Could not save the theme preference.';
        this.applyTheme();
      }
    });
  }

  private applyTheme(): void {
    document.documentElement.setAttribute('data-theme', this.darkTheme ? 'dark' : 'light');
  }

  onKeyDown(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.send();
    }
  }

  send(): void {
    const text = this.input.trim();
    if (!text || this.busy || this.clearingChats) return;
    if (!this.activeSession) {
      this.status = 'Create or select a chat first.';
      return;
    }

    const originalTitle = this.activeSession.title;
    if (originalTitle === 'New chat') {
      const preview = text.length > 42 ? text.slice(0, 42) + '...' : text;
      this.activeSession.title = preview;
      const inList = this.sessions.find(s => s.id === this.activeSession?.id);
      if (inList) inList.title = preview;
    }

    const request: ActiveChatRequest = {
      requestId: crypto.randomUUID(),
      sessionId: this.activeSession.id,
      model: this.selectedModel,
      prompt: text,
      userMessage: { role: 'user', content: text },
      originalTitle,
      stopRequested: false,
      restorePromptOnStop: true
    };
    this.activeChatRequest = request;
    this.input = '';
    this.messages.push(request.userMessage);
    this.status = '';
    this.busy = true;
    this.stoppingChat = false;
    this.busyMessage = /compare|comparison|difference|diff/i.test(text)
      ? 'Comparing remote branches and preparing line-by-line changes...'
      : 'Thinking...';
    this.shouldScroll = true;

    this.chatSubscription = this.http.post<any>(`${this.api}/api/chat`, {
      session_id: request.sessionId,
      message: text,
      request_id: request.requestId,
      model: request.model
    }).subscribe({
      next: result => {
        if (this.activeChatRequest !== request) return;
        if (result.cancelled || request.stopRequested) {
          this.finishStoppedRequest(request);
          return;
        }

        // Deduplicate RAG source filenames
        const uniqueSources: string[] = Array.from(
          new Set<string>((result.sources || []).map((x: any) => x.filename))
        );

        this.messages.push({
          role: 'assistant',
          content: result.answer,
          sources: uniqueSources,
          tools: result.tools_used || [],
          gitComparison: result.git_comparison || undefined
        });
        const details: string[] = [];
        if (result.mcp_servers_used?.length) {
          const labels: Record<string, string> = {
            calculator: 'Calculator',
            countries: 'Countries',
            repository: 'Repository Intelligence'
          };
          details.push(
            `MCP: ${result.mcp_servers_used.map((name: string) => labels[name] || name).join(', ')}`
          );
        }
        if (result.tools_used?.length) {
          details.push(`Tools: ${Array.from(new Set(result.tools_used)).join(', ')}`);
        }
        if (uniqueSources.length) {
          details.push(`RAG sources: ${uniqueSources.join(', ')}`);
        }

        this.status = details.join(' · ');
        this.activeChatRequest = null;
        this.chatSubscription = null;
        this.busy = false;
        this.stoppingChat = false;
        this.busyMessage = 'Thinking...';
        this.shouldScroll = true;
        this.loadSessions();
      },
      error: err => {
        if (this.activeChatRequest !== request || request.stopRequested) return;
        this.messages.push({
          role: 'assistant',
          content: err.error?.detail || 'Request failed. Please check the backend connection.'
        });
        this.activeChatRequest = null;
        this.chatSubscription = null;
        this.busy = false;
        this.stoppingChat = false;
        this.busyMessage = 'Thinking...';
        this.shouldScroll = true;
      }
    });
  }

  stopGeneration(restorePrompt = true): void {
    const request = this.activeChatRequest;
    if (!request || this.stoppingChat) return;
    request.stopRequested = true;
    request.restorePromptOnStop = restorePrompt;
    this.stoppingChat = true;
    this.http.post<{ stopped: boolean }>(
      `${this.api}/api/chat/${request.requestId}/stop`,
      {}
    ).subscribe({
      next: result => {
        if (this.activeChatRequest !== request) return;
        if (result.stopped) {
          this.finishStoppedRequest(request);
          return;
        }
        request.stopRequested = false;
        this.stoppingChat = false;
        this.status = 'The request is no longer active. Please wait for its response.';
      },
      error: () => {
        if (this.activeChatRequest !== request) return;
        request.stopRequested = false;
        this.stoppingChat = false;
        this.status = 'Could not stop generation. It may still be processing.';
      }
    });
  }

  private finishStoppedRequest(request: ActiveChatRequest): void {
    if (this.activeChatRequest !== request) return;
    this.chatSubscription?.unsubscribe();
    this.chatSubscription = null;
    this.activeChatRequest = null;
    this.busy = false;
    this.stoppingChat = false;
    this.busyMessage = 'Thinking...';

    if (this.activeSession?.id === request.sessionId) {
      this.messages = this.messages.filter(message => message !== request.userMessage);
      if (request.restorePromptOnStop) this.input = request.prompt;
      if (this.activeSession.title !== request.originalTitle) {
        this.activeSession.title = request.originalTitle;
        const inList = this.sessions.find(session => session.id === request.sessionId);
        if (inList) inList.title = request.originalTitle;
      }
      this.status = request.restorePromptOnStop
        ? 'Generation stopped. Edit your question and send it again.'
        : '';
      this.shouldScroll = true;
    }
  }

  workflowForComparison(comparison: any): any {
    if (!comparison) return null;
    return [...this.pullRequestWorkflows].reverse().find(workflow =>
      workflow.status !== 'cancelled' &&
      workflow.comparison?.source_branch === comparison.source_branch &&
      workflow.comparison?.target_branch === comparison.target_branch &&
      workflow.comparison?.source_commit === comparison.source_commit &&
      workflow.comparison?.target_commit === comparison.target_commit
    ) || null;
  }

  canSelectPullRequestChanges(workflow: any): boolean {
    return workflow?.status === 'selecting' || workflow?.status === 'preview_ready';
  }

  isWholeFileSelected(workflow: any, path: string): boolean {
    return (workflow?.selection?.files || []).includes(path);
  }

  isHunkSelected(workflow: any, path: string, index: number): boolean {
    return (workflow?.selection?.hunks?.[path] || []).includes(index);
  }

  hasPullRequestSelection(workflow: any): boolean {
    const selection = workflow?.selection;
    return !!selection && ((selection.files || []).length > 0 ||
      Object.values(selection.hunks || {}).some((indexes: any) => indexes.length > 0));
  }

  startPullRequest(comparison: any): void {
    this.startPullRequestWorkflow(comparison, false);
  }

  startFullBranchPullRequest(comparison: any): void {
    this.startPullRequestWorkflow(comparison, true);
  }

  private startPullRequestWorkflow(comparison: any, fullBranch: boolean): void {
    if (!this.activeSession || this.pullRequestBusy) return;
    const sessionId = this.activeSession.id;
    this.pullRequestBusy = true;
    this.status = fullBranch
      ? 'Preparing a full-branch GitLab merge request…'
      : 'Preparing a selective GitLab merge request…';
    this.http.post<any>(
      `${this.api}/api/sessions/${sessionId}/pull-requests${fullBranch ? '/full-branch' : ''}`,
      { source_branch: comparison.source_branch, target_branch: comparison.target_branch }
    ).subscribe({
      next: workflow => {
        if (this.activeSession?.id !== sessionId) {
          this.pullRequestBusy = false;
          return;
        }
        this.pullRequestWorkflows = [...this.pullRequestWorkflows, workflow];
        const message = this.messages.find(item => item.gitComparison === comparison);
        if (message) message.gitComparison = workflow.comparison;
        this.pullRequestBusy = false;
        this.status = fullBranch
          ? 'Review the full branch comparison, preview, then confirm the merge request.'
          : 'Choose whole files or individual change sections, then preview before publishing.';
        this.shouldScroll = true;
      },
      error: error => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        this.status = error.error?.detail || 'Could not prepare the merge request workflow.';
      }
    });
  }

  toggleWholeFile(workflow: any, path: string, event: Event): void {
    if (!this.canSelectPullRequestChanges(workflow)) return;
    const checked = (event.target as HTMLInputElement).checked;
    const selection = workflow.selection || { files: [], hunks: {} };
    const files = new Set<string>(selection.files || []);
    const hunks = { ...(selection.hunks || {}) };
    if (checked) {
      files.add(path);
      delete hunks[path];
    } else {
      files.delete(path);
    }
    workflow.selection = { files: Array.from(files), hunks };
    this.invalidatePullRequestPreview(workflow);
  }

  togglePullRequestHunk(workflow: any, path: string, index: number, event: Event): void {
    if (!this.canSelectPullRequestChanges(workflow) || this.isWholeFileSelected(workflow, path)) return;
    const checked = (event.target as HTMLInputElement).checked;
    const selection = workflow.selection || { files: [], hunks: {} };
    const hunks = { ...(selection.hunks || {}) };
    const indexes = new Set<number>(hunks[path] || []);
    if (checked) indexes.add(index);
    else indexes.delete(index);
    if (indexes.size) hunks[path] = Array.from(indexes).sort((a, b) => a - b);
    else delete hunks[path];
    workflow.selection = { files: selection.files || [], hunks };
    this.invalidatePullRequestPreview(workflow);
  }

  invalidatePullRequestPreview(workflow: any): void {
    workflow.status = 'selecting';
    workflow.preview = null;
    workflow.error = null;
    this.confirmPullRequest = false;
    this.schedulePullRequestDraftSave(workflow);
  }

  schedulePullRequestDraftSave(workflow: any): void {
    if (!this.activeSession) return;
    if (this.selectionSaveTimer) clearTimeout(this.selectionSaveTimer);
    const sequence = ++this.selectionSaveSequence;
    const sessionId = this.activeSession.id;
    this.selectionSaveTimer = setTimeout(() => {
      this.http.put<any>(
        `${this.api}/api/sessions/${sessionId}/pull-requests/${workflow.id}/selection`,
        this.pullRequestPayload(workflow)
      ).subscribe({
        next: saved => {
          if (sequence === this.selectionSaveSequence && this.activeSession?.id === sessionId) {
            this.replacePullRequestWorkflow(saved);
          }
        },
        error: error => {
          if (sequence === this.selectionSaveSequence && this.activeSession?.id === sessionId) {
            workflow.error = error.error?.detail || 'Could not save this merge request draft.';
          }
        }
      });
    }, 250);
  }

  previewPullRequest(workflow: any): void {
    if (!this.activeSession || this.pullRequestBusy) return;
    const sessionId = this.activeSession.id;
    if (this.selectionSaveTimer) clearTimeout(this.selectionSaveTimer);
    this.selectionSaveTimer = null;
    this.pullRequestBusy = true;
    workflow.error = null;
    this.http.post<any>(
      `${this.api}/api/sessions/${sessionId}/pull-requests/${workflow.id}/preview`,
      this.pullRequestPayload(workflow)
    ).subscribe({
      next: preview => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        this.replacePullRequestWorkflow(preview);
        this.confirmPullRequest = false;
        this.status = workflow.mode === 'full_branch'
          ? 'Preview is ready. Review the full branch comparison before creating the merge request.'
          : 'Preview is ready. Review the selected changes before creating the merge request.';
        this.shouldScroll = true;
      },
      error: error => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        workflow.error = error.error?.detail || (
          workflow.mode === 'full_branch'
            ? 'Could not build the full-branch preview.'
            : 'Could not build the selected-change preview.'
        );
      }
    });
  }

  createPullRequest(workflow: any): void {
    if (!this.activeSession || !this.confirmPullRequest || this.pullRequestBusy ||
        workflow.status !== 'preview_ready') return;
    const sessionId = this.activeSession.id;
    this.pullRequestBusy = true;
    workflow.status = 'creating';
    workflow.error = null;
    this.http.post<any>(
      `${this.api}/api/sessions/${sessionId}/pull-requests/${workflow.id}/create`,
      { confirmed: true }
    ).subscribe({
      next: created => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        this.replacePullRequestWorkflow(created);
        this.confirmPullRequest = false;
        this.status = 'GitLab merge request created successfully.';
        this.loadSessions();
      },
      error: error => {
        this.pullRequestBusy = false;
        if (this.activeSession?.id !== sessionId) return;
        workflow.status = 'failed';
        workflow.error = error.error?.detail || 'GitLab could not create the merge request.';
        this.http.get<any>(
          `${this.api}/api/sessions/${sessionId}/pull-requests/latest`
        ).subscribe({
          next: saved => {
            if (saved && this.activeSession?.id === sessionId) {
              this.replacePullRequestWorkflow(saved);
            }
          }
        });
      }
    });
  }

  cancelPullRequest(workflow: any): void {
    if (!this.activeSession || this.pullRequestBusy) return;
    const sessionId = this.activeSession.id;
    this.cancelScheduledDraftSave();
    this.http.post<any>(
      `${this.api}/api/sessions/${sessionId}/pull-requests/${workflow.id}/cancel`,
      {}
    ).subscribe({
      next: cancelled => {
        if (this.activeSession?.id !== sessionId) return;
        this.replacePullRequestWorkflow(cancelled);
        this.confirmPullRequest = false;
        this.status = 'Merge request draft cancelled. No branch was published.';
      },
      error: error => {
        if (this.activeSession?.id !== sessionId) return;
        workflow.error = error.error?.detail || 'Could not cancel this merge request draft.';
      }
    });
  }

  pullRequestPayload(workflow: any): any {
    return {
      selection: workflow.selection || { files: [], hunks: {} },
      title: workflow.title || '',
      body: workflow.body || '',
      draft: !!workflow.draft
    };
  }

  adjustPullRequestSelection(workflow: any): void {
    workflow.status = 'selecting';
    workflow.preview = null;
    this.confirmPullRequest = false;
    this.schedulePullRequestDraftSave(workflow);
  }

  cancelScheduledDraftSave(): void {
    if (this.selectionSaveTimer) clearTimeout(this.selectionSaveTimer);
    this.selectionSaveTimer = null;
    this.selectionSaveSequence += 1;
  }

  resetPullRequestUi(): void {
    this.cancelScheduledDraftSave();
    this.pullRequestBusy = false;
    this.confirmPullRequest = false;
  }

  replacePullRequestWorkflow(workflow: any): void {
    const index = this.pullRequestWorkflows.findIndex(item => item.id === workflow.id);
    if (index < 0) this.pullRequestWorkflows.push(workflow);
    else this.pullRequestWorkflows[index] = workflow;
    this.pullRequestWorkflows = [...this.pullRequestWorkflows];
  }

  triggerFileSelect(): void {
    if (this.uploading || !this.activeSession) return;
    this.fileInput?.nativeElement.click();
  }

  onFileSelected(event: Event): void {
    const target = event.target as HTMLInputElement;
    const selectedFile = target.files?.[0];
    if (!selectedFile || !this.activeSession) return;

    this.uploading = true;
    this.uploadingFileName = selectedFile.name;
    this.status = '';

    const data = new FormData();
    data.append('file', selectedFile);

    this.http.post<any>(`${this.api}/api/sessions/${this.activeSession.id}/documents`, data).subscribe({
      next: r => {
        this.documents.push({
          id: r.document_id || r.id,
          filename: r.filename
        });
        const chunkText = r.chunks ? ` (${r.chunks} chunks)` : '';
        this.status = `Indexed ${r.filename}${chunkText}`;
        this.uploading = false;
        this.uploadingFileName = '';
        if (this.fileInput) this.fileInput.nativeElement.value = '';
        this.loadSessions();
      },
      error: e => {
        this.status = e.error?.detail || 'File upload failed.';
        this.uploading = false;
        this.uploadingFileName = '';
        if (this.fileInput) this.fileInput.nativeElement.value = '';
      }
    });
  }

  deleteDocument(doc: SessionDocument): void {
    if (!this.activeSession || this.deletingDocIds.has(doc.id)) return;
    this.deletingDocIds.add(doc.id);

    this.http.delete(`${this.api}/api/sessions/${this.activeSession.id}/documents/${doc.id}`).subscribe({
      next: () => {
        this.documents = this.documents.filter(d => d.id !== doc.id);
        this.deletingDocIds.delete(doc.id);
        this.status = `Removed ${doc.filename} from context`;
      },
      error: e => {
        this.deletingDocIds.delete(doc.id);
        this.status = e.error?.detail || `Failed to delete ${doc.filename}`;
      }
    });
  }

  track(index: number): number {
    return index;
  }
}
