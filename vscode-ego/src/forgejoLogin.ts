import * as vscode from 'vscode';
import { EgoApiError, type EgoApi, type AuthResponse } from './api';
import { ForgejoCallbacks, FORGEJO_CALLBACK_PATH, FORGEJO_EXTENSION_ID, openTaskIdFromUri, runBrowserLoginFlow } from './forgejoFlow';

const callbacks = new ForgejoCallbacks();

export function registerForgejoUriHandler(context: vscode.ExtensionContext): void {
    context.subscriptions.push(vscode.window.registerUriHandler({
        handleUri: uri => {
            const taskId = openTaskIdFromUri(uri);
            if (taskId) {
                void vscode.commands.executeCommand('ego.openTaskById', taskId);
                return;
            }
            callbacks.handleUri(uri);
        },
    }));
}

/** Both sign-in methods run in Cogito's browser cabinet. */
export async function browserLogin(api: EgoApi): Promise<AuthResponse | undefined> {
    const providers = await api.authProviders();
    if (!providers.forgejo && !providers.local) throw new Error('На сервере не настроен ни один способ входа.');
    let legacyForgejo = false;
    const loginApi = {
        async start(challenge: string, callback: string) {
            try {
                return await api.startEditorLogin(challenge, callback);
            } catch (error) {
                if (!(error instanceof EgoApiError) || error.status !== 404) throw error;
                if (!providers.forgejo) throw new Error('Обнови сервер Cogito для входа из VS Code через веб-кабинет.');
                legacyForgejo = true;
                return api.startForgejo(challenge, callback);
            }
        },
        exchange(state: string, verifier: string, ticket: string) {
            return legacyForgejo
                ? api.exchangeForgejo(state, verifier, ticket)
                : api.exchangeEditorLogin(state, verifier, ticket);
        },
    };
    // asExternalUri binds the return to this window, including desktop Remote SSH/WSL.
    const callbackUri = await vscode.env.asExternalUri(vscode.Uri.parse(
        `${vscode.env.uriScheme}://${FORGEJO_EXTENSION_ID}${FORGEJO_CALLBACK_PATH}`,
    ));
    if (!['vscode', 'vscode-insiders'].includes(callbackUri.scheme)) {
        throw new Error('Возврат из браузера работает в десктопном VS Code или VS Code Insiders.');
    }
    return vscode.window.withProgress(
        { location: vscode.ProgressLocation.Notification, title: 'Cogito: войди в веб-кабинете', cancellable: true },
        async (progress, cancellation) => {
            let active = true;
            let cancelled = false;
            const isCancelled = () => cancelled || cancellation.isCancellationRequested;
            const offerManualLogin = (url: string) => {
                progress.report({ message: 'Открой ссылку в браузере вручную. Ожидаю подтверждения входа…' });
                void vscode.window.showInformationMessage(
                    'Браузер не открыт автоматически. Если ты выбрал Copy, открой скопированную ссылку вручную — вход продолжает ожидать подтверждения.',
                    'Скопировать ссылку', 'Отменить вход',
                ).then(async action => {
                    if (!active || isCancelled()) return;
                    if (action === 'Отменить вход') {
                        cancelled = true;
                    } else if (action === 'Скопировать ссылку') {
                        try {
                            await vscode.env.clipboard.writeText(url);
                            if (active && !isCancelled()) progress.report({ message: 'Ссылка скопирована. Открой её в браузере; я жду подтверждения входа…' });
                        } catch {
                            if (active && !isCancelled()) void vscode.window.showErrorMessage('Не удалось скопировать ссылку. Повтори «Cogito: Войти».');
                        }
                    }
                }, () => undefined);
            };
            try {
                return await runBrowserLoginFlow(
                    loginApi,
                    callbackUri.toString(true),
                    callbacks,
                    url => Promise.resolve(vscode.env.openExternal(vscode.Uri.parse(url))),
                    isCancelled,
                    undefined,
                    offerManualLogin,
                );
            } finally {
                active = false;
            }
        },
    );
}
