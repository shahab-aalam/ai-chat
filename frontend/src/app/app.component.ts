import { Component, OnInit, ViewChild, ElementRef, AfterViewChecked } from '@angular/core';
import { HttpClient } from '@angular/common/http';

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
}

@Component({
  selector: 'app-root',
  templateUrl: './app.component.html'
})
export class AppComponent implements OnInit, AfterViewChecked {
  @ViewChild('messagesContainer') private messagesContainer?: ElementRef;
  @ViewChild('fileInput') private fileInput?: ElementRef<HTMLInputElement>;

  api = 'http://127.0.0.1:8000';
  sessions: ChatSession[] = [];
  activeSession: ChatSession | null = null;
  messages: ChatMessage[] = [];
  documents: SessionDocument[] = [];
  input = '';
  busy = false;
  busyMessage = 'Thinking...';
  uploading = false;
  uploadingFileName = '';
  deletingDocIds = new Set<string>();
  status = '';
  private shouldScroll = false;

  constructor(private http: HttpClient) {}

  ngOnInit(): void {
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

  loadSessions(): void {
    this.http.get<ChatSession[]>(`${this.api}/api/sessions`).subscribe({
      next: rows => (this.sessions = rows),
      error: () => (this.status = 'Cannot reach FastAPI backend. Make sure it is running.')
    });
  }

  newChat(): void {
    this.http.post<ChatSession>(`${this.api}/api/sessions`, {}).subscribe({
      next: s => {
        this.activeSession = s;
        this.messages = [];
        this.documents = s.documents || [];
        this.status = '';
        this.loadSessions();
      },
      error: () => (this.status = 'Failed to create a new chat session.')
    });
  }

  openChat(s: ChatSession): void {
    this.http.get<ChatSession>(`${this.api}/api/sessions/${s.id}`).subscribe({
      next: full => {
        this.activeSession = full;
        this.messages = (full.messages || []).map((message: any) => ({
          ...message,
          gitComparison: message.metadata?.git_comparison || undefined
        }));
        this.documents = full.documents || [];
        this.status = '';
        this.shouldScroll = true;
      },
      error: () => (this.status = 'Failed to load chat session.')
    });
  }

  deleteChat(s: ChatSession, event: Event): void {
    event.stopPropagation();
    this.http.delete(`${this.api}/api/sessions/${s.id}`).subscribe({
      next: () => {
        if (this.activeSession?.id === s.id) {
          this.activeSession = null;
          this.messages = [];
          this.documents = [];
          this.status = '';
        }
        this.loadSessions();
      },
      error: () => (this.status = 'Failed to delete chat session.')
    });
  }

  onKeyDown(event: KeyboardEvent): void {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      this.send();
    }
  }

  send(): void {
    const text = this.input.trim();
    if (!text || this.busy) return;
    if (!this.activeSession) {
      this.status = 'Create or select a chat first.';
      return;
    }

    // Optimistically update session title in UI if it is still "New chat"
    if (this.activeSession.title === 'New chat') {
      const preview = text.length > 42 ? text.slice(0, 42) + '...' : text;
      this.activeSession.title = preview;
      const inList = this.sessions.find(s => s.id === this.activeSession?.id);
      if (inList) inList.title = preview;
    }

    this.input = '';
    this.messages.push({ role: 'user', content: text });
    this.busy = true;
    this.busyMessage = /compare|comparison|difference|diff/i.test(text)
      ? 'Comparing remote branches and preparing line-by-line changes...'
      : 'Thinking...';
    this.shouldScroll = true;

    this.http.post<any>(`${this.api}/api/chat`, {
      session_id: this.activeSession.id,
      message: text
    }).subscribe({
      next: result => {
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
        this.busy = false;
        this.busyMessage = 'Thinking...';
        this.shouldScroll = true;
        this.loadSessions();
      },
      error: err => {
        this.messages.push({
          role: 'assistant',
          content: err.error?.detail || 'Request failed. Please check the backend connection.'
        });
        this.busy = false;
        this.busyMessage = 'Thinking...';
        this.shouldScroll = true;
      }
    });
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
